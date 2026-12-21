"""Project delivery plans are guidance. Only registered activities count as progress."""
import re
import unicodedata

import business as biz

PHASES = {"s1": "立项与授权", "s2": "资料建档", "s3": "资产核查与处置", "s4": "复核与交付"}


def _step(key, title, action, evidence, trigger="", required=False):
    return dict(id=key, title=title, action=action, evidence=evidence,
                trigger=trigger, requiresEvidence=required or bool(trigger))


def _node(key, phase, name, criterion, steps):
    return dict(id=key, phase=phase, name=name, criterion=criterion, steps=steps)


NODES = [
    _node('M11', 's1', '委托范围登记', '核对委托主体、代理事项及授权边界。', [
        _step('scope-identity', '核对委托身份', '逐笔核对委托人以何种身份主张权利；受让份额另查受让依据。', '委托合同、持有或受让凭证'),
        _step('scope-compare', '对照既有诉讼与申报范围', '将起诉对象、请求和金额与本次申报逐项对照，列出重合或待确认之处。', '诉讼文书、申报说明及对照记录'),
        _step('scope-mandate', '确认受托事项', '与委托人核对申报、参会、表决或另行主张分别由谁办理。', '委托合同及确认记录', required=True),
    ]),
    _node('M12', 's1', '授权资料交接', '核对授权书、交件人、接收人和移交日期。', [
        _step('authority-review', '检查代理权限', '对照事项查签署主体、代理人、授权范围和期限。', '签署的授权委托书'),
        _step('authority-sign', '补签所缺授权', '写清需补签哪份文件、对应事项及签回方式。', '授权缺项记录、签回文件', '经办人核实授权缺项'),
        _step('authority-handover', '登记签章件交接', '记录文件版本、交件人、收件人和交接日。', '签章件及交接清单', required=True),
    ]),
    _node('M13', 's1', '经办人与协作分工', '明确主办、协办、复核及委托人配合事项。', [
        _step('team-roles', '分派经办和复核', '登记律师团队中谁负责材料、数字核对和法律复核。', '项目分工记录'),
        _step('team-contact', '核对客户联系人', '记录谁可以接收通报、提供材料或作出决定。', '委托人确认的联系及授权记录'),
        _step('team-handover', '交接未结事项', '逐项交代正在等谁、已取得哪些原件和下一次跟进安排。', '交接记录及未办清单', '项目更换经办人'),
    ]),
    _node('M21', 's2', '首轮原件建档', '按资料包、接收批次和原目录核对文件。', [
        _step('intake-batch', '登记接收批次', '记录谁在何日交来哪个资料包，保留原目录和文件名。', '收件记录、文件清单'),
        _step('intake-check', '清点可读原件', '逐份核对页数、签章及可读性，标记缺页和重复版本。', '原件、缺页或版本记录'),
        _step('intake-request', '向交件人补取缺件', '指出缺哪一页或哪个版本，记录请求和实际收到的补件。', '补件清单与交接记录', '清点后发现具体材料缺口'),
    ]),
    _node('M22', 's2', '产品与底层标的对照', '核对合同约定与原件披露的标的，未披露部分留待补证。', [
        _step('product-position', '把材料对应到申报笔次', '逐笔关联认购或受让文件、持仓记录、付款与兑付凭证。', '产品期类、原表序号及相应原件'),
        _step('product-contract', '定位合同约定的投向', '摘取投资范围和约定标的，保留条款、版本和出处。', '合同或说明书条款'),
        _step('product-transfer', '核实实际资金去向', '按凭证核对交易双方、日期、金额和直接去向，标明仍缺的下一段依据。', '银行流水、回单或正式披露', '取得可定位到账户或交易的凭据'),
    ]),
    _node('M23', 's2', '资料索引归档', '保留原件路径、版本、引用位置及材料缺口。', [
        _step('index-references', '建立证据索引', '为每项申报事实登记可打开的原件、表号和笔次。', '证据目录及原文位置'),
        _step('index-versions', '区分原始、修订和提交版本', '核对同名文件的形成日期、修订来源及正式采用版本。', '版本对照记录'),
        _step('index-gaps', '交接未核材料', '列明待补什么、向谁补和由谁继续跟进。', '缺件清单及经办记录'),
    ]),
    _node('claim-filing', 's3', '申报与提交凭证', '核对申报金额、正式提交件和收件回执。', [
        _step('filing-request', '补取实际提交材料及回执', '向申报团队核实提交渠道，补取提交版、附件清单和平台回执或其他可核验的提交记录。', '提交材料、附件目录及收件凭证'),
        _step('filing-reconcile', '核对申报金额与版本', '按原表序号核对本金、利息、费用及实际提交版本，保留差异和采用口径。', '金额说明书、逐笔核对和版本记录'),
        _step('filing-proof', '登记正式递交记录', '按提交凭证录入实际递交日、经办人、平台记录及对应文件版本。', '申报回执或可核验的提交凭证', '已取得可核对的递交凭据'),
    ]),
    _node('claim-feedback', 's3', '审查与补正', '收到审查反馈后核对金额、补正要求及期限。', [
        _step('feedback-check', '核实审查或补正反馈', '向实际经办团队核实是否收到反馈，记下核实日期、联系人及回复。', '往来记录或办理说明'),
        _step('feedback-notice', '登记补正通知', '记录实际收件日、所涉笔次、缺失事项及文书列明的要求。经办律师核定期限。', '补正通知或正式反馈', '收到补正要求'),
        _step('feedback-supplement', '提交补正材料', '逐项对应通知要求，留存补正版本、实际交件日期和提交结果。', '补正清单、提交件与交件凭证', '已明确需补正的事项'),
        _step('feedback-table', '逐项核对债权表', '按委托人和原申报笔次对照债权性质、申报额、审查额和差额理由。', '债权表或审查意见、原申报明细', '取得债权表或审查意见'),
        _step('feedback-objection', '跟进异议', '核对理由及授权，由律师确认程序和起算依据，跟踪提交及答复。', '异议依据、提交记录及管理人答复', '经办律师确认有具体异议'),
        _step('feedback-result', '登记法院确认结果', '按裁定或生效文书核对债权性质、确认金额及范围。', '法院裁定或相关生效文书', '收到对应确认文书'),
    ]),
    _node('claim-meeting', 's3', '债权人会议跟进', '取得会议通知后登记时间、议题及参会授权。', [
        _step('meeting-check', '核实会议通知', '向经办团队核实通知是否已到，梳理本户申报情况和拟询问的问题。', '本次沟通记录及问题清单'),
        _step('meeting-receive', '登记正式会议通知', '登记收件日、通知来源、参会方式；文书已明确开会日期时同步日历。', '法院或管理人的会议通知', '取得正式会议通知'),
        _step('meeting-authority', '确认参会人和权限', '按通知核对参会方式、参会人、签到要求及委托书权限。如需客户补签，另行指派。', '会议通知、参会授权及确认记录', '收到会议通知'),
        _step('meeting-agenda', '准备参会议题', '对照会议材料核对本户债权和待询事项，将需要客户决定的问题单列。', '通知、议程、债权表及拟询事项', '收到会议通知'),
        _step('meeting-attend', '登记实际参会情况', '记录实际参会日期、人员、议题、核查情况和仍待答复的问题。', '参会记录、会议材料或会议纪要', '会议实际召开'),
        _step('meeting-vote', '记录表决及授权', '逐项核对是否有表决权、代理权限及客户意见，保存实际投票结果。', '表决事项、授权依据与投票凭证', '会议有表决事项且本方有权表决'),
        _step('meeting-report', '整理纪要并向客户报告', '整理与本户有关的结果及后续动作，经复核后按授权范围通报。', '会议纪要、客户通报及发送记录', '取得实际参会记录或会议材料形成结果'),
    ]),
    _node('property-evidence', 's3', '财产线索核查', '核对披露来源、权属及相关交易凭证。', [
        _step('property-identify', '登记标的与披露来源', '按原文登记标的名称、归属说明和引用位置，区分信托项下与公司固有财产。', '财产报告、权属文件或原文线索'),
        _step('property-value', '核对估值依据', '核对估值对象、基准日、评估方法和出具方。', '估值报告或正式披露', '取得估值材料'),
        _step('property-sale', '核对处置安排', '从本户债权人立场核对处置标的、方案及披露价格。', '处置公告、方案或价格披露', '收到与该标的有关的处置文件'),
        _step('property-question', '跟进处置疑问', '留存疑问依据，请律师确认是否以及向谁反映，跟踪答复。', '请示、书面意见及答复', '对具体处置事项有疑问'),
    ]),
    _node('M41', 's4', '阶段结论复核', '复核结论、原件引用及尚待核实事项。', [
        _step('review-facts', '核对本期事实和金额', '逐项核对实际发生日、金额口径、原件位置及仍待核实的结论。', '本期进展、核对记录及原件'),
        _step('review-sign', '留存复核意见', '写明哪些结论可对外使用，哪些须退回经办补证。', '复核记录及获准版本'),
        _step('review-distribution', '核对本户分配安排', '核对分配依据、参与金额、收款安排及分次分配说明。', '正式分配方案或通知', '取得涉及本户的分配方案或通知'),
        _step('review-payment', '核实实际到账', '按每笔收款凭证核对日期、金额及对应分配批次。', '到账流水或收款凭证', '取得可核对的实际到账凭据'),
    ]),
    _node('M42', 's4', '委托方阶段通报', '核对通报的披露范围、定稿和送达记录。', [
        _step('report-draft', '整理阶段通报', '写明本期做了什么、有哪些依据、下一步等谁以及客户需配合什么。', '阶段通报草稿、关联凭证'),
        _step('report-disclosure', '核准共享范围', '核对获准接收人、脱敏情况及本次可发附件。', '披露授权及定稿'),
        _step('report-send', '登记通报送达', '记录实际发给谁、发送日期、版本及回执情况。', '定稿、发送记录或签收凭证', required=True),
    ]),
    _node('M43', 's4', '成果移交与回执', '核对交付件、接收回执及后续交接事项。', [
        _step('delivery-pack', '整理交付包', '按委托范围核对报告、附件、原件索引和需继续办理的事项。', '交付目录与定稿'),
        _step('delivery-receipt', '核对接收凭证', '记录实际接收人、日期和签收范围，未获签收的继续跟进。', '客户回执或其他接收记录', '取得接收凭证'),
        _step('delivery-followup', '移交后续责任', '为尚待补证、继续监控或另行授权的事项指定接手人。', '交接清单及经办记录'),
    ]),
]

BY_NODE = {n["id"]: n for n in NODES}
BY_STEP = {s["id"]: s for n in NODES for s in n["steps"]}


def visible_nodes(client, records):
    if not client:
        return NODES
    visible = {r.get("milestone") for r in records}
    return [dict(id=n["id"], phase=n["phase"], name=n["name"], steps=[])
            for n in NODES if n["id"] in visible]


def position(data, prior=None):
    prior = dict(prior) if prior else {}
    phase = biz._choice(data.get("phase", prior.get("phase", "")), {"", *PHASES}, "项目阶段")
    nodes = {n["id"] for n in NODES if n["phase"] == phase}
    milestone = biz._choice(data.get("milestone", prior.get("milestone", "")), {"", *nodes}, "交付节点")
    steps = {s["id"] for s in BY_NODE.get(milestone, {}).get("steps", [])}
    step = biz._choice(data.get("stepId", prior.get("stepId", "")), {"", *steps}, "办理步骤")
    return dict(phase=phase, milestone=milestone, stepId=step)


def filed_amount(value, step):
    text = unicodedata.normalize("NFKC", biz._string(value, "正式提交金额", 34))
    if not text:
        return ""
    if step != "filing-proof":
        raise biz.BusinessError(400, "仅正式递交记录可填写提交金额")
    if re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})+(?:[.][0-9]{1,2})?", text):
        text = text.replace(",", "")
    if not re.fullmatch(r"[0-9]{1,24}(?:[.][0-9]{1,2})?", text):
        raise biz.BusinessError(400, "请按提交件填写人民币金额，最多两位小数")
    whole, _, fraction = text.partition(".")
    return f"{int(whole)}.{fraction.ljust(2, '0')}"
