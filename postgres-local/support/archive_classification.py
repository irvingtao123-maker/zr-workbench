"""按原件用途判定项目案卷二级目录。函数只读取提交的字节。"""
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata

from .research_sources import document_fragments


TAXONOMY = json.loads(Path(__file__).with_name("archive-taxonomy.json").read_text("utf-8"))
RULES = [child for group in TAXONOMY["groups"] for child in group["children"]]
NAMES = {item["code"]: item["name"] for item in RULES}
RULE_BY_TERM = {}
for rule in RULES:
    for word in rule["titles"] + rule["terms"]:
        RULE_BY_TERM.setdefault(word, []).append(rule["code"])
MATCH = re.compile("|".join(sorted(map(re.escape, RULE_BY_TERM), key=len, reverse=True)))
TITLES = {rule["code"]: set(rule["titles"]) for rule in RULES}
TITLE_EXCLUSION = re.compile(
    r"[。；;，,：:！？!?]|见附件|参见|提供|提交|核对原件|请核|附上|补交|尚缺|待补|需补|另附|根据|依据|详见|尚无|缺少|"
    r"仅供|列示|应当|用于|载明|收到|尚未|尚需|需要|复印件见"
)
TITLE_END = re.compile(r"(?:合同|协议|权证书?|证明|通知书?|清单|核对表|报告|摘[录要]|"
                       r"方案|汇总表|登记表|明细表?|裁定书?|确认记录|记录|回单|回执|核对单|意见书?|"
                       r"备忘录|工作底稿|台账|专用章|文书|认定书|申请书|"
                       r"[（(](?:草案|初稿|定稿|正本|副本|修订版|签字版|盖章版)[)）])+$")


def normalized(value):
    return "".join(unicodedata.normalize("NFKC", value).split())


def classify_document(filename, content):
    digest = sha256(content).hexdigest()
    filename_hints = [rule["code"] for rule in RULES
                      if any(word in normalized(Path(filename).stem) for word in rule["titles"])]
    headings = {}
    body_terms = {}
    first_hit = {}
    warnings = []
    has_text = False

    def result(status, reason, codes=()):
        codes = list(dict.fromkeys(codes))
        top = codes[0] if codes else None
        location, quote = headings.get(top) or first_hit.get(top, ("", ""))
        return {"status": status, "code": top if status == "classified" else None,
                "candidates": codes[:3], "reason": reason, "excerpt": quote,
                "location": location, "digest": digest}

    try:
        for location, line in document_fragments(filename, content, warnings, raw_cells=True):
            compact = normalized(line)
            if not compact:
                continue
            has_text = True
            is_heading = len(compact) <= 60 and not TITLE_EXCLUSION.search(compact)
            for match in MATCH.finditer(compact):
                term = match.group()
                for code in RULE_BY_TERM[term]:
                    cited = first_hit.get(code)
                    if not cited or is_heading and code not in headings:
                        # Quote from the same fragment as the match, including late matches in long paragraphs.
                        offset = max(0, match.start() - 24)
                        excerpt = line.strip() if len(line.strip()) <= 160 else compact[offset:offset + 120]
                        cited = (location, excerpt)
                        first_hit.setdefault(code, cited)
                    body_terms.setdefault(code, set()).add(term)
                    if (is_heading and term in TITLES[code] and
                            (match.end() == len(compact) or TITLE_END.fullmatch(compact[match.end():]))):
                        headings.setdefault(code, cited)
    except (ValueError, OSError, NotImplementedError) as error:
        return result("unclassified", str(error), filename_hints)

    ranked = sorted(body_terms, key=lambda code: (code in headings, len(body_terms[code])), reverse=True)
    if not has_text:
        return result("unclassified", "未读到可核对的正文；扫描件可补传文字版或人工归档。", filename_hints)
    if warnings:
        return result("provisional" if ranked or filename_hints else "unclassified",
                      " ".join(dict.fromkeys(warnings)) + " 请核对完整原件。", ranked + filename_hints)
    if len(headings) > 1:
        return result("provisional", "正文出现多类文书标题，请确认这份原件的主要用途。", ranked)
    if not ranked:
        if filename_hints:
            return result("provisional", "文件名提示了用途，正文缺少相应依据。", filename_hints)
        return result("unclassified", "正文未找到可确定文书用途的标题或业务字段。")
    top = ranked[0]
    if filename_hints and top not in filename_hints:
        return result("provisional", "正文与文件名指向不同目录，请核对原件；正文候选排在首位。", ranked + filename_hints)
    if top in headings:
        return result("classified", "正文标题对应“" + NAMES[top] + "”。", [top])
    well_supported = [code for code in ranked if len(body_terms[code]) >= 3]
    if len(well_supported) == 1 and (len(ranked) == 1 or len(body_terms[ranked[1]]) <= 1):
        words = sorted(body_terms[top])[:4]
        return result("classified", "正文含有" + "、".join(words) + "。", [top])
    return result("provisional", "正文含相关业务用语，尚需确认文件的主要用途。", ranked)
