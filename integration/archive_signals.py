"""Bounded, local extraction for the archive. Only dictionary tokens can reach the model."""
from pathlib import Path
import re
import tempfile
import time

import analysis
import file_classification as rules
import ocr

MAX_BYTES = 48 * 1024 * 1024
WORDS = set(rules.RULE_BY_TERM) | set("""
信托合同 补充协议 合同 信托协议 认购 认购书 申购 资金信托 信托计划 信托受益权 受益权 受益人
风险揭示 风险申明 风险 说明书 投资说明书 认购确认 份额确认 确认书 资金运用 预期收益 收益
投向 投资范围 投资标的 投资策略 产品说明 资产管理 份额 报告 信息披露 季度报告 管理报告 存续 兑付
收益分配 交易确认 转让协议 转让申请 受让 转让 交易合同 借款 债权转让 担保 抵押 质押 证明书
评估 处置 拍卖 价格 估价 产权 权证 登记证书 不动产 登记资料 股权 挂牌
付款人 收款人 收款 付款 转入 转出 支付 交易明细 交易记录 交易凭证 交易时间 交易信息 余额
电子回单 回单 转账 凭证 汇款 入账 汇入 收据 打款 划款 单据 指令 回款 账户 流水 对账 明细表
交割 尾款 结算 银行 银行卡 开户行 金额 交易摘要 账号 户名 交易日期 转账成功 电子渠道
申报金额 申报 债权人会议 债权人 债权表 债权确认 债权申报 计息 利息 计算表 本金 债权清单
答辩状 答辩 判决书 民事起诉状 起诉状 上诉状 诉状 起诉 证据目录 证据清单 补充证据 诉讼证据
原告 被告 诉讼请求 民初 民终 证据 证明目的 质证 质证意见 庭审 笔录 裁定 判决 法院 异议
执行 诉讼费 案件受理费 申请书 财产保全 保全 诉讼 立案 撤诉 代理词 仲裁 公证 再审 答复意见
法律意见 复核 意见书 代理意见 审查意见 法律分析 审查 研判 函件 律师函 回函 函 通知 通知书
送达 签收 回执 邮寄 快递 传票 开庭通知 催告 催收 短信 邮件 地址确认
聊天记录 聊天 微信 微信聊天 微信截图 对话 语音 沟通 截图 证据底稿 取证 证据材料
授权委托 委托代理合同 委托代理 授权 委托书 代理合同 律师事务所 所函 律师执业证 代理人 身份证
营业执照 身份证明 身份信息 身份证件 复印件 当事人 法定代表人 律师证 授权书 主体资格 委托人
清单 材料 费用 发票 工作记录 会议纪要 工作交接 项目分工 业务报告 会议 成果 交付 报告书
""".split())
_TOKEN = re.compile("|".join(sorted(map(re.escape, WORDS), key=lambda x:(-len(x), x))))


def words(value, maximum=16):
    """No names, paths, identifiers, amounts, raw OCR, or instructions leave this function."""
    return list(dict.fromkeys(_TOKEN.findall(rules.normalized(value[:32000]))))[:maximum]


def _pdf_sample(body):
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder, "first.pdf")
        text = Path(folder, "first.txt")
        source.write_bytes(body)
        ocr._run("pdftotext", ["-f","1","-l","2","-layout","-enc","UTF-8",str(source),str(text)],15)
        raw = text.read_text(encoding="utf8",errors="ignore")[:32000]
        if len(re.findall(r"[\u4e00-\u9fff]", raw)) >= 12:
            return raw, "text"
        rows=ocr.extract_scan_page(source,1,folder,time.monotonic()+26)
        return "\n".join(t for _,t in rows), "ocr"


def sample(suffix, body):
    if not body or len(body)>MAX_BYTES:
        return [],"unreadable"
    try:
        if suffix==".pdf":
            content,source=_pdf_sample(body)
        elif suffix in (".doc",".xls"):
            from case_redact import _legacy
            content="\n".join(text for _,text in _legacy(suffix,body))
            source="text"
        else:
            parts=analysis._segments("document"+suffix,body,[],allow_ocr=True)
            content="\n".join(parts.values())
            source="ocr" if suffix in (".png",".jpg",".jpeg") else "text"
        return words(content),source
    except Exception:
        # OCR and document decoders may fail; never put parser text or filenames in the archive.
        return [],"unreadable"
