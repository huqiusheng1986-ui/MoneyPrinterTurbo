"""为已确认的五个对标选题生成原创医学审核交接包。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
from typing import Any, Mapping
from uuid import uuid4

from app.services import health_content


class BenchmarkFiveTopicBatchError(ValueError):
    """对标五题批次的输入或输出不安全。"""


_TARGET_ACCOUNT = "心上解忧铺减脂观"
_BATCH_ID = "HB20260829"
_REVIEWER_REQUESTED = "胡秋生"
_MEDICAL_REVIEW = {
    "status": "pending",
    "reviewer": "",
    "reviewed_at": "",
    "notes": "等待真实医学人工审核；不得将批次范围确认视为医学批准。",
}
_AUTOMATED_QA = {"status": "pending", "checked_at": ""}
_FINAL_QA = {"status": "pending", "reviewer": "", "reviewed_at": ""}
_QUALITY = {
    "topic_value": 19,
    "medical_credibility": 18,
    "retention": 18,
    "visual_explanation": 14,
    "save_value": 14,
    "follow_conversion": 8,
}


_ITEM_SPECS: tuple[dict[str, Any], ...] = (
    {
        "source_topic_id": "topic-56de7e1e8ab06cdef40ac4ac",
        "source_raw_title": "体重突然涨了1-2斤，就是长胖了吗？90%的人都不知道长1斤纯脂肪究竟需要多大的热量缺口！",
        "topic": "体重突然涨了一两斤，就是长胖了吗",
        "scenario": "早晨称重时发现数字比前一天高了一两斤",
        "hook": "一天多一两斤，先别急着把它全算成脂肪。",
        "core_claim": "单次体重变化不能直接等同于脂肪变化，应统一条件观察连续趋势。",
        "mechanism": "短期体重还会受到体内水分、钠和碳水摄入、胃肠内容物及排便等因素影响。",
        "action": "使用同一台秤，在相近时间和相似穿着下规律记录，并以连续趋势代替单次判断。",
        "interaction": "画面让水分、盐分、进食和排便四个变量依次进入体重数字，再切换到趋势线。",
        "medical_attention": "若体重无明显原因地快速、持续变化，或伴随水肿、气短等不适，应咨询医疗专业人员。",
        "applicable_to": ["希望更稳定观察日常体重趋势的成年人"],
        "not_applicable_to": ["需要医生监测液体平衡或处于孕期、重大疾病治疗期的人群"],
        "script": "今天上秤，突然多了一两斤，先别急着把它全算成脂肪。短期数字还会受饮水、盐分、进食和排便等影响。更有用的做法，是用同一台秤，在相近时间和相似穿着下记录，每周看一次连续趋势。不要因为一个数字就极端节食或临时加练。若体重在没有明显原因的情况下快速、持续变化，或同时出现水肿、气短等不适，应咨询医疗专业人员。",
        "sources": [
            {
                "title": "How to record your weight",
                "publisher": "NHS England",
                "url": "https://www.england.nhs.uk/long-read/how-to-record-your-weight/",
                "published_at": "2023-12-01",
            },
            {
                "title": "7 Possible Reasons Why Your Weight Fluctuates",
                "publisher": "Cleveland Clinic",
                "url": "https://health.clevelandclinic.org/weight-fluctuations",
                "published_at": "2024-07-26",
            },
        ],
        "claims": [
            "同一台秤、相近时间和相似穿着有助于提高多次记录的可比性。",
            "水分、饮食和消化等因素可造成短期体重波动。",
        ],
        "cards": [
            ("钩子", "一天 +1—2斤，就全是脂肪？", "体重数字快速上跳，脂肪图标保持不变"),
            ("拆解", "先看短期变量", "水杯、盐勺、餐盘、排便四个图标依次入场"),
            ("数据互动", "同一数字，多种来源", "四条变量滑杆推动体重数字上下浮动"),
            ("正确观察", "固定称重条件", "同一台秤、晨间、相似穿着逐项打勾"),
            ("趋势", "别让一天替你下结论", "七日折线替代单个红色数字"),
            ("避免误区", "不极端节食，不临时加练", "两个冲动按钮被柔和锁定"),
            ("边界", "异常持续变化，要专业判断", "趋势持续异常时出现咨询提示"),
        ],
    },
    {
        "source_topic_id": "topic-seed-13",
        "source_raw_title": "减肥时是体重秤的变化重要，还是围度的变化重要？",
        "topic": "体重没变、围度变了，算不算在进步",
        "scenario": "体重数字没有变化，但衣服腰部变得宽松",
        "hook": "体重没动，裤腰松了，这当然值得记录。",
        "core_claim": "体重和腰围提供不同信息，结合多项连续记录比单看一个数字更完整。",
        "mechanism": "体重反映总体重量，腰围帮助描述腹部尺寸，两者都受测量条件和短期波动影响。",
        "action": "固定时间、位置和方法，连续记录体重、腰围、活动耐力和习惯变化。",
        "interaction": "画面让体重、腰围、活动耐力和习惯四张数据卡合并成一张趋势面板。",
        "medical_attention": "如需判断个人健康风险，应由医疗专业人员结合病史和其他指标评估。",
        "applicable_to": ["正在记录生活方式变化且希望观察多维进展的成年人"],
        "not_applicable_to": ["需要专业营养治疗、术后康复或特殊疾病管理的人群"],
        "script": "体重没变，裤腰却松了，这算不算进步？当然值得记录，但也别把围度当成唯一答案。体重、腰围和日常状态提供的是不同信息，测量时最好固定位置、时间和方法，再看几周的变化。把体重趋势、腰围、活动耐力和生活习惯放在一起，比盯着单次数字更完整。若你需要判断个人健康风险，应由医疗专业人员结合具体情况评估。",
        "sources": [
            {
                "title": "Healthy Weight",
                "publisher": "U.S. Centers for Disease Control and Prevention",
                "url": "https://www.cdc.gov/diabetes/living-with/healthy-weight.html",
                "published_at": "2024-05-15",
            },
            {
                "title": "Intensive Weight Management Programme",
                "publisher": "Cambridge University Hospitals NHS Foundation Trust",
                "url": "https://www.cuh.nhs.uk/patient-information/intensive-weight-management-programme-phase-i-initial-weight-loss-plan-solid-food/",
                "published_at": "2026-02-25",
            },
        ],
        "claims": [
            "体重与腰围是不同的观察维度。",
            "除体重外，还可以记录生活方式和日常能力方面的变化。",
        ],
        "cards": [
            ("钩子", "体重没动，裤腰松了", "人物拉开裤腰，秤面数字保持不变"),
            ("判断", "算进步吗？值得记录", "进度章出现，但不显示夸张成功承诺"),
            ("双指标", "体重 ≠ 腰围", "秤面和软尺在左右两侧独立变化"),
            ("数据互动", "再加两张生活数据卡", "活动耐力与习惯卡滑入仪表盘"),
            ("统一测量", "同位置、同时间、同方法", "三个量尺校准点依次锁定"),
            ("看趋势", "几周变化，比单次更完整", "四条小趋势线同步展开"),
            ("边界", "健康风险要综合评估", "数据面板收拢为专业咨询提示"),
        ],
    },
    {
        "source_topic_id": "topic-da287ea36721c4f8e9ac96b5",
        "source_raw_title": "上班族减肥，外卖这样点...",
        "topic": "上班族点外卖，怎样搭配更均衡",
        "scenario": "工作日午餐在外卖菜单中快速做选择",
        "hook": "点外卖不用先背一堆卡路里，先把餐盒分成几类。",
        "core_claim": "外卖搭配可优先兼顾蔬菜、蛋白质类食物、适量主食和无糖饮水。",
        "mechanism": "用食物类别和烹调方式做选择，比追逐一个统一热量数字更容易执行。",
        "action": "先找蔬菜，再选鱼蛋豆或瘦肉，保留适量主食，饮料优先水或无糖选项。",
        "interaction": "空餐盒被蔬菜、蛋白质类食物和主食依次填充，炸物与浓汁频率提示同步变化。",
        "medical_attention": "有特殊疾病、过敏或其他饮食限制的人，应听从医疗专业人员或专业建议。",
        "applicable_to": ["需要在普通外卖菜单中做日常均衡选择的上班族"],
        "not_applicable_to": ["有明确医嘱饮食、严重食物过敏或吞咽障碍的人群"],
        "script": "上班点外卖，不用先背一堆卡路里。打开菜单时，可以先找蔬菜，再找一份鱼、蛋、豆制品或瘦肉类食物，主食保留适量，饮料尽量选水或无糖选项。炸物、浓汁和高盐加工肉不必彻底禁止，但别让它们每次都占满餐盒。这个方法强调食物种类和可持续性，不是统一处方；有特殊疾病或饮食限制的人应听从医疗专业人员或专业建议。",
        "sources": [
            {
                "title": "Healthy Food Preparation",
                "publisher": "USDA MyPlate",
                "url": "https://www.myplate.gov/sites/default/files/2024-06/TipSheet-27-Healthy-Food-Prep.pdf",
                "published_at": "2022-03-01",
            },
            {
                "title": "国家卫生健康委2022年6月27日新闻发布会文字实录",
                "publisher": "中华人民共和国国家卫生健康委员会",
                "url": "https://www.nhc.gov.cn/xcs/c100122/202206/d4941efa5d6544e2abac68127c3238c0.shtml",
                "published_at": "2022-06-27",
            },
            {
                "title": "2025年健康饮食核心信息",
                "publisher": "中华人民共和国国家卫生健康委员会",
                "url": "https://www.nhc.gov.cn/sps/c100088/202505/6b7a718abd4848e8a3e98fc561a8858b.shtml",
                "published_at": "未标注",
                "accessed_at": "2026-08-29",
            },
        ],
        "claims": [
            "日常餐食应重视食物多样与合理搭配。",
            "烹调方式和食品标签有助于识别钠、饱和脂肪与添加糖。",
        ],
        "cards": [
            ("钩子", "外卖不必先算卡路里", "菜单数字淡出，空餐盒成为主角"),
            ("第一步", "先找蔬菜", "蔬菜从菜单飞入餐盒"),
            ("第二步", "再找一份蛋白质类食物", "鱼、蛋、豆、瘦肉轮播可选"),
            ("第三步", "主食保留适量", "主食滑杆从零回到适中位置"),
            ("饮料", "水或无糖选项优先", "含糖饮料与水杯完成替换动画"),
            ("频率", "炸物浓汁，别每次占满", "餐盒占比随点击动态变化"),
            ("边界", "特殊饮食限制听专业建议", "过敏与医嘱图标出现"),
        ],
    },
    {
        "source_topic_id": "topic-3e5470dd91271bda7b419577",
        "source_raw_title": "为什么减肥一定要吃够蛋白质？",
        "topic": "减脂期为什么不能忽略蛋白质",
        "scenario": "为了控制体重而把正餐缩减成单一蔬菜",
        "hook": "一说蛋白质，很多人只想到鸡胸肉和蛋白粉。",
        "core_claim": "蛋白质类食物应在均衡饮食中占有位置，来源宜多样，不是越多越好。",
        "mechanism": "蛋白质来源包括鱼、蛋、奶、豆类、坚果和瘦肉，个体需要量受多种因素影响。",
        "action": "在每餐整体搭配中检查是否有一种合适的蛋白质来源，并与蔬菜和主食协调。",
        "interaction": "鸡胸肉单选框扩展成鱼蛋奶豆坚果瘦肉转盘，再与蔬菜和主食拼成完整餐盘。",
        "medical_attention": "肾脏疾病等特殊情况不要照搬网络摄入数字，应咨询医疗专业人员。",
        "applicable_to": ["希望改善普通日常膳食结构的成年人"],
        "not_applicable_to": ["患有肾脏疾病或需要限制蛋白质摄入的人群"],
        "script": "减脂期一提蛋白质，很多人马上想到鸡胸肉和蛋白粉。其实蛋白质来源不只一种，鱼、蛋、奶、豆类、坚果和瘦肉都可以轮换。重点不是越多越好，也不是把主食和蔬菜挤掉，而是在整体均衡里给蛋白质类食物留位置。具体需要量会受年龄、体型、活动量和健康状况影响；肾脏疾病等特殊情况，不要照搬网络数字，应咨询医疗专业人员。",
        "sources": [
            {
                "title": "Protein Foods",
                "publisher": "USDA MyPlate",
                "url": "https://www.myplate.gov/web/web/eat-healthy/protein-foods",
                "published_at": "未标注",
                "accessed_at": "2026-08-29",
            },
            {
                "title": "国家卫生健康委2024年11月14日新闻发布会文字实录",
                "publisher": "中华人民共和国国家卫生健康委员会",
                "url": "https://www.nhc.gov.cn/xcs/c100122/202411/f63a9692d1294dd19c595dce73404417.shtml",
                "published_at": "2024-11-14",
            },
        ],
        "claims": [
            "蛋白质类食物有多种动物性和植物性来源。",
            "具体需要量会受年龄、体型和活动量等因素影响。",
        ],
        "cards": [
            ("钩子", "蛋白质不只鸡胸肉", "鸡胸肉与蛋白粉站在单一聚光灯下"),
            ("扩展", "鱼、蛋、奶、豆、坚果、瘦肉", "六类食物围成可旋转选择盘"),
            ("原则", "来源可以轮换", "选择盘每日切换不同图标"),
            ("数据互动", "不是越多越好", "蛋白质滑杆超过合适区后停止"),
            ("均衡", "别把蔬菜和主食挤掉", "三类食物拼合为完整餐盘"),
            ("个体差异", "年龄、体型、活动量会影响需要", "三项参数改变需求指示器"),
            ("边界", "特殊情况别照搬网络数字", "网络数字模糊，专业咨询提示清晰"),
        ],
    },
    {
        "source_topic_id": "topic-afe9fe694f274217c72dd436",
        "source_raw_title": "体重不动也许是遇到了平台期，试试以下4个小技巧",
        "topic": "体重一段时间不动，先排查哪些干扰",
        "scenario": "连续几次称重数字相近，开始怀疑进入平台期",
        "hook": "体重一段时间没动，先别急着给自己贴上平台期标签。",
        "core_claim": "判断趋势前应先统一测量条件，并排查饮食、睡眠、活动和记录偏差。",
        "mechanism": "称重时间、近期盐分和进食量、睡眠、活动以及观察窗口都可能影响表面趋势。",
        "action": "核对测量条件与近期生活记录，再观察连续几周，而不是根据少数几天定性。",
        "interaction": "平台期标签被四张排查卡拆开，校准后由连续趋势线重新给出观察结果。",
        "medical_attention": "若体重异常变化、伴随明显不适或正在使用可能影响体重的药物，应咨询医疗专业人员。",
        "applicable_to": ["希望排查普通生活因素并改善体重记录质量的成年人"],
        "not_applicable_to": ["存在明显不适、近期快速变化或正在接受相关医疗治疗的人群"],
        "script": "体重一段时间没动，先别立刻认定自己进入了平台期。先核对四件事：是不是换了称重时间，近期盐分和进食量有没有变化，睡眠和活动有没有改变，记录是不是只挑了几天看。把测量条件统一，再看连续几周的趋势，往往比一天一个结论更可靠。如果体重异常变化、伴随明显不适，或你正在使用可能影响体重的药物，应咨询医疗专业人员。",
        "sources": [
            {
                "title": "Steps for Losing Weight",
                "publisher": "U.S. Centers for Disease Control and Prevention",
                "url": "https://www.cdc.gov/healthy-weight-growth/losing-weight/index.html",
                "published_at": "2025-01-17",
            },
            {
                "title": "How to record your weight",
                "publisher": "NHS England",
                "url": "https://www.england.nhs.uk/long-read/how-to-record-your-weight/",
                "published_at": "2023-12-01",
            },
            {
                "title": "体重管理年，这些核心知识请记牢",
                "publisher": "中国疾病预防控制中心",
                "url": "https://www.chinacdc.cn/jkkp/mxfcrb/fpdx/202506/t20250603_307226.html",
                "published_at": "2025-06-03",
            },
        ],
        "claims": [
            "体重管理记录可以同时关注饮食、活动、睡眠和压力等因素。",
            "称重条件一致和观察连续趋势有助于减少单次数字的误导。",
        ],
        "cards": [
            ("钩子", "不动＝平台期？先别贴标签", "平台期标签悬停但不落下"),
            ("排查一", "称重时间变了吗", "早晚时钟推动同一秤面变化"),
            ("排查二", "盐分和进食量变了吗", "盐勺与餐盘调节数据条"),
            ("排查三", "睡眠和活动变了吗", "睡眠环与步行动画同步变化"),
            ("排查四", "是不是只挑几天看", "零散日期补齐为连续日历"),
            ("重新判断", "统一条件，看连续几周", "校准标记后展开多周趋势线"),
            ("边界", "异常变化或用药影响，要专业判断", "药物与不适图标触发咨询提示"),
        ],
    },
)


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise BenchmarkFiveTopicBatchError(f"JSON 包含重复字段: {key}")
        result[key] = value
    return result


def _is_reparse(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return path.is_symlink() or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _reject_reparse_chain(path: Path, *, include_leaf: bool) -> None:
    candidate = path.absolute()
    parts = list(candidate.parents)
    parts.reverse()
    if include_leaf:
        parts.append(candidate)
    for part in parts:
        if part.exists() and _is_reparse(part):
            raise BenchmarkFiveTopicBatchError(f"不接受符号链接或重解析点: {part}")


def _load_json(path: Path, label: str) -> dict[str, Any]:
    _reject_reparse_chain(path, include_leaf=True)
    if not path.is_file():
        raise BenchmarkFiveTopicBatchError(f"{label}不存在: {path}")
    if path.stat().st_size > 10 * 1024 * 1024:
        raise BenchmarkFiveTopicBatchError(f"{label}超过10MB限制")
    try:
        payload = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BenchmarkFiveTopicBatchError(f"{label}不是有效UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise BenchmarkFiveTopicBatchError(f"{label}根节点必须是对象")
    return payload


def _validate_catalog(catalog: Mapping[str, Any]) -> list[dict[str, Any]]:
    if catalog.get("target_account") != _TARGET_ACCOUNT:
        raise BenchmarkFiveTopicBatchError("目标账号证据已变更")
    topics = catalog.get("topics")
    if not isinstance(topics, list):
        raise BenchmarkFiveTopicBatchError("目标选题证据已变更：topics 缺失")
    by_id: dict[str, Mapping[str, Any]] = {}
    for item in topics:
        if not isinstance(item, Mapping):
            raise BenchmarkFiveTopicBatchError("目标选题证据已变更：题目记录无效")
        topic_id = item.get("source_topic_id")
        if isinstance(topic_id, str) and topic_id not in by_id:
            by_id[topic_id] = item

    selected: list[dict[str, Any]] = []
    for spec in _ITEM_SPECS:
        source = by_id.get(spec["source_topic_id"])
        if source is None or source.get("raw_title") != spec["source_raw_title"]:
            raise BenchmarkFiveTopicBatchError(
                f"目标选题证据已变更: {spec['source_topic_id']}"
            )
        evidence = source.get("source_evidence")
        if not isinstance(evidence, list) or not evidence:
            raise BenchmarkFiveTopicBatchError(
                f"目标选题证据已变更: {spec['source_topic_id']} 缺少来源"
            )
        selected.append(dict(source))
    return selected


def _validate_batch(batch: Mapping[str, Any]) -> list[dict[str, Any]]:
    if batch.get("batch_id") != _BATCH_ID:
        raise BenchmarkFiveTopicBatchError("批次ID与已确认范围不一致")
    if batch.get("publication_policy") != "human_only_all_four":
        raise BenchmarkFiveTopicBatchError("批次不得启用自动发布")
    topics = batch.get("topics")
    if not isinstance(topics, list) or len(topics) != 10:
        raise BenchmarkFiveTopicBatchError("批次必须保留10题独立库存")

    selected: list[dict[str, Any]] = []
    for index, spec in enumerate(_ITEM_SPECS, start=1):
        item = topics[index - 1]
        expected_id = f"HC20260829-{index:03d}"
        if (
            not isinstance(item, Mapping)
            or item.get("slot") != index
            or item.get("content_id") != expected_id
            or item.get("topic") != spec["topic"]
            or item.get("state") != "research_pending"
        ):
            raise BenchmarkFiveTopicBatchError(
                f"第{index}题与已确认的制作范围不一致"
            )
        selected.append(dict(item))
    return selected


def _build_manifest(batch_item: Mapping[str, Any], spec: Mapping[str, Any]) -> dict[str, Any]:
    manifest = {
        "content_id": batch_item["content_id"],
        "batch_id": _BATCH_ID,
        "category": batch_item["category"],
        "audience": batch_item["audience"],
        "topic": batch_item["topic"],
        "scenario": spec["scenario"],
        "hook": spec["hook"],
        "core_claim": spec["core_claim"],
        "mechanism": spec["mechanism"],
        "action": spec["action"],
        "interaction": spec["interaction"],
        "applicable_to": spec["applicable_to"],
        "not_applicable_to": spec["not_applicable_to"],
        "medical_attention": spec["medical_attention"],
        "sources": spec["sources"],
        "medical_review": dict(_MEDICAL_REVIEW),
        "automated_qa": dict(_AUTOMATED_QA),
        "final_qa": dict(_FINAL_QA),
        "quality": dict(_QUALITY),
    }
    return health_content.validate_manifest(manifest)


def _build_storyboard(content_id: str, spec: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": "benchmark-original-storyboard-outline-v1",
        "content_id": content_id,
        "format": "1080x1920",
        "style": "2.5D生活场景+程序化数据互动",
        "originality": {
            "benchmark_reuse": "仅使用公开题面作为选题证据",
            "prohibited": ["对标原视频画面", "对标原音轨", "对标角色", "对标视觉识别组合"],
            "asset_plan": "原创生成式生活场景与人物；中文、数字、图表由程序渲染",
        },
        "cards": [
            {
                "index": index,
                "role": role,
                "on_screen_text": text,
                "visual_interaction": visual,
            }
            for index, (role, text, visual) in enumerate(spec["cards"], start=1)
        ],
    }


def _build_evidence(
    content_id: str,
    catalog_item: Mapping[str, Any],
    spec: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "schema": "benchmark-original-topic-evidence-v1",
        "content_id": content_id,
        "selection_method": "目标账号公开题面启发，重新核验并原创表达",
        "benchmark": {
            "account": _TARGET_ACCOUNT,
            "source_topic_id": spec["source_topic_id"],
            "raw_title": spec["source_raw_title"],
            "source_evidence": catalog_item["source_evidence"],
        },
        "verified_claims": [
            {"claim": claim, "source_urls": [source["url"] for source in spec["sources"]]}
            for claim in spec["claims"]
        ],
        "authoritative_sources": spec["sources"],
        "medical_status": "pending_human_review",
        "copying_boundary": "不得复用对标脚本、画面、声音、角色、封面或视觉识别组合。",
    }


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _build_handoff(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema": "benchmark-five-topic-medical-review-handoff-v1",
        "batch_id": _BATCH_ID,
        "status": "medical_review_pending",
        "reviewer_requested": _REVIEWER_REQUESTED,
        "approval_record_present": False,
        "distribution_capability_absent": True,
        "review_scope": "逐条核对核心结论、边界、就医提醒、口语稿及来源；批准、退回或注明修改。",
        "approval_warning": "此交接包没有任何医学批准记录；上一条样片的批准不适用于本批次。",
        "items": items,
    }


def _handoff_markdown(handoff: Mapping[str, Any]) -> str:
    lines = [
        "# 首批五题医学审核交接",
        "",
        "状态：**等待医学人工审核**",
        "",
        "审核请求人：胡秋生（仅为待审核人，不表示已经批准）",
        "",
        "> 上一条样片的批准不适用于本批次。本包不得用于配音、成片或发布，直至五条内容逐条留存真实审核结果。",
        "",
    ]
    for index, item in enumerate(handoff["items"], start=1):
        lines.extend(
            [
                f"## {index}. {item['topic']}",
                "",
                f"- 内容编号：{item['content_id']}",
                f"- 对标题面证据：{item['source_raw_title']}",
                f"- 原创口语稿：`topics/{item['content_id']}/narration-script-v01.txt`",
                f"- 事实与来源：`topics/{item['content_id']}/evidence-v01.json`",
                f"- 医学边界：`topics/{item['content_id']}/manifest-v01.json`",
                f"- 2.5D分镜：`topics/{item['content_id']}/storyboard-outline-v01.json`",
                "- 审核结论：待填写（批准 / 退回）",
                "- 审核意见：待填写",
                "",
            ]
        )
    lines.extend(
        [
            "## 审核后继续方式",
            "",
            "仅当五条内容逐条记录真实审核者、时间和意见后，才进入已批准音色、字幕、预览和成片阶段。发布始终由人工执行。",
            "",
        ]
    )
    return "\n".join(lines)


def _artifact_receipts(root: Path) -> dict[str, Any]:
    artifacts = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name == "artifact-receipts-v1.json":
            continue
        data = path.read_bytes()
        artifacts.append(
            {
                "path": path.relative_to(root).as_posix(),
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            }
        )
    return {"schema": "artifact-receipts-v1", "artifacts": artifacts}


def _validate_staging(root: Path, expected_count: int) -> None:
    handoff_path = root / "medical-review-handoff-v1.json"
    handoff = _load_json(handoff_path, "医学审核交接")
    if (
        handoff.get("status") != "medical_review_pending"
        or handoff.get("approval_record_present") is not False
        or len(handoff.get("items", [])) != expected_count
    ):
        raise BenchmarkFiveTopicBatchError("生成的医学审核交接不完整")
    for item in handoff["items"]:
        topic_root = root / "topics" / item["content_id"]
        manifest = _load_json(topic_root / "manifest-v01.json", "内容清单")
        health_content.validate_manifest(manifest)
        if manifest["medical_review"] != _MEDICAL_REVIEW:
            raise BenchmarkFiveTopicBatchError("生成内容错误地包含医学批准")


def prepare_review_pack(catalog_path: Path, batch_path: Path, output_path: Path) -> dict[str, Any]:
    """原子生成五题审核包；已存在输出绝不覆盖。"""
    catalog_path = Path(catalog_path).absolute()
    batch_path = Path(batch_path).absolute()
    output_path = Path(output_path).absolute()
    _reject_reparse_chain(output_path.parent, include_leaf=True)
    if output_path.exists() or output_path.is_symlink():
        raise BenchmarkFiveTopicBatchError(f"输出目录已存在，拒绝覆盖: {output_path}")
    if not output_path.parent.is_dir():
        raise BenchmarkFiveTopicBatchError(f"输出父目录不存在: {output_path.parent}")

    catalog = _load_json(catalog_path, "对标题库")
    batch = _load_json(batch_path, "健康批次")
    catalog_items = _validate_catalog(catalog)
    batch_items = _validate_batch(batch)

    staging = output_path.parent / f".{output_path.name}.staging-{uuid4().hex}"
    try:
        staging.mkdir(mode=0o700)
        topics_root = staging / "topics"
        topics_root.mkdir()
        handoff_items: list[dict[str, Any]] = []
        for spec, catalog_item, batch_item in zip(
            _ITEM_SPECS, catalog_items, batch_items, strict=True
        ):
            content_id = batch_item["content_id"]
            topic_root = topics_root / content_id
            topic_root.mkdir()
            manifest = _build_manifest(batch_item, spec)
            evidence = _build_evidence(content_id, catalog_item, spec)
            storyboard = _build_storyboard(content_id, spec)
            _write_json(topic_root / "manifest-v01.json", manifest)
            _write_json(topic_root / "evidence-v01.json", evidence)
            _write_json(topic_root / "storyboard-outline-v01.json", storyboard)
            (topic_root / "narration-script-v01.txt").write_text(
                spec["script"].strip() + "\n", encoding="utf-8", newline="\n"
            )
            handoff_items.append(
                {
                    "content_id": content_id,
                    "topic": batch_item["topic"],
                    "source_topic_id": spec["source_topic_id"],
                    "source_raw_title": spec["source_raw_title"],
                    "medical_review_status": "pending",
                }
            )

        handoff = _build_handoff(handoff_items)
        _write_json(staging / "medical-review-handoff-v1.json", handoff)
        (staging / "medical-review-handoff.md").write_text(
            _handoff_markdown(handoff), encoding="utf-8", newline="\n"
        )
        _write_json(staging / "artifact-receipts-v1.json", _artifact_receipts(staging))
        _validate_staging(staging, expected_count=5)
        os.replace(staging, output_path)
    except Exception:
        if staging.exists() and staging.parent == output_path.parent and staging.name.startswith(
            f".{output_path.name}.staging-"
        ):
            shutil.rmtree(staging)
        raise

    return {
        "status": "medical_review_pending",
        "batch_id": _BATCH_ID,
        "item_count": 5,
        "output": str(output_path.resolve()),
        "next_action": "由胡秋生对同一交接包中的5条原创稿与医学边界逐条审核",
    }
