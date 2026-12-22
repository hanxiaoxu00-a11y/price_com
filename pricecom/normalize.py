"""把不同站点返回的原始商品整理成统一口径。"""

from __future__ import annotations

import re
from typing import Any

from .util import clean_text, safe_round, to_float

TOKEN_FIELDS = ("input_per_1m", "output_per_1m", "cache_read_per_1m", "cache_write_per_1m")
TOKEN_FIELD_LABELS = {
    "input_per_1m": "输入",
    "output_per_1m": "输出",
    "cache_read_per_1m": "缓存读",
    "cache_write_per_1m": "缓存写",
}
KEYWORD_GROUPS = {
    "brand": "品牌",
    "plan": "套餐",
    "form": "形态",
    "duration": "时长",
    "feature": "功能",
    "trait": "属性",
}

_CN_DIGITS = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9,
}


def parse_number_like(text: str) -> float | None:
    """解析阿拉伯数字或常见中文数字（一、十二、二十三、两）。"""
    text = str(text).strip()
    try:
        return float(text)
    except ValueError:
        pass
    if not text or any(ch not in "一二两三四五六七八九十" for ch in text):
        return None
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        return float(tens * 10 + ones)
    if len(text) == 1:
        return float(_CN_DIGITS.get(text, 0)) if text in _CN_DIGITS else None
    return None


def duration_keyword_label(months: float) -> str:
    if abs(months - 1) < 1e-6:
        return "1 个月（月卡）"
    if abs(months - 12) < 1e-6:
        return "12 个月（年卡）"
    if abs(months - 24) < 1e-6:
        return "24 个月（2 年）"
    return f"{months:g} 个月"


def price_text(value: float | None, currency: str) -> str:
    if value is None:
        return "未公开"
    symbol = "¥" if currency == "CNY" else "$" if currency == "USD" else f"{currency} "
    return f"{symbol}{value:g}"


class Normalizer:
    def __init__(self, catalog: dict[str, Any]):
        self.catalog = catalog
        focus = catalog.get("api_focus") or {}
        self.focus_vendors = set(focus.get("vendors") or [])
        self.vendor_labels = dict(focus.get("vendor_labels") or {})
        self.focus_types = set(focus.get("types") or ["text"])
        self.exclude_patterns = [re.compile(p, re.I) for p in (focus.get("exclude_id_patterns") or [])]
        self.token_fields = tuple(focus.get("token_price_fields") or TOKEN_FIELDS)

        accounts = catalog.get("accounts") or {}
        self.families = self._compile_rules(accounts.get("families"))
        self.family_labels = {key: label for key, label, _pattern in self.families}
        self.category_family_hints = [
            (str(rule["key"]), re.compile(rule["pattern"], re.I))
            for rule in accounts.get("category_family_hints") or []
        ]
        self.plans = self._compile_rules(accounts.get("plans"))
        self.forms = self._compile_rules(accounts.get("forms"))
        self.form_labels = {key: label for key, label, _pattern in self.forms}
        self.variants = self._compile_rules(accounts.get("variant_patterns"))
        self.hard_finished_re = re.compile(
            accounts.get("hard_finished_pattern") or r"成品号|成品账号|成品|直登号|普号|成品账户",
            re.I,
        )
        self.self_topup_re = re.compile(
            accounts.get("self_topup_pattern")
            or r"充值|直充|直冲|代充|代订阅|代开通?|自助兑换|兑换月卡|兑换卡|兑换码|卡密|激活码|激活链接|卡充|到号|ios\s*渠道",
            re.I,
        )
        self.card_re = re.compile(
            accounts.get("card_pattern") or r"兑换码|兑换卡|礼品卡|激活码|激活链接|卡密\s*自助|自助.{0,6}卡密",
            re.I,
        )
        self.account_only_re = re.compile(accounts.get("account_only_pattern") or r"账号|会员账号|个人账号", re.I)
        self.hint_finished_tags = {str(t).lower() for t in (accounts.get("hint_finished_tags") or ["成品号", "成品账号"])}
        self.hint_self_topup_tags = {
            str(t).lower() for t in (accounts.get("hint_self_topup_tags") or ["卡充", "自动充值", "直充", "代充", "官方直充"])
        }
        self.service_patterns = [re.compile(p, re.I) for p in (accounts.get("service_patterns") or [])]
        self.soft_service_patterns = [
            re.compile(p, re.I) for p in (accounts.get("soft_service_patterns") or [])
        ]
        self.account_signal_re = re.compile(
            accounts.get("account_signal_pattern") or r"成品号|成品账号|直充|代充|充值|订阅|兑换|月卡|年卡",
            re.I,
        )
        self.credit_patterns = [re.compile(p, re.I) for p in (accounts.get("credit_patterns") or [])]
        fv = accounts.get("face_value_pattern") or r"(\d+(?:\.\d+)?)\s*元"
        self.face_value_re = re.compile(fv, re.I)
        self.duration_rules = []
        for rule in accounts.get("duration_patterns") or []:
            self.duration_rules.append((re.compile(rule["pattern"], re.I), float(rule.get("multiplier", 1))))
        self.ambiguous_duration_re = re.compile(
            accounts.get("ambiguous_duration_pattern")
            or r"\d+(?:\.\d+)?\s*[-–—~到至]\s*\d+(?:\.\d+)?\s*个?月"
        )
        self.duration_context_re = re.compile(
            accounts.get("duration_context_reject_pattern")
            or r"(?:质保|活满|用满|使用|已用|有效期|续期|满)\s*$",
            re.I,
        )
        self.negated_finished_re = re.compile(r"不是成品号|不是成品账号|非成品号|非成品账号")
        self.comparable_families = set(
            accounts.get("comparable_families") or ["openai", "anthropic", "google", "xai"]
        )
        # 除明确的 other 外，配置里列出的所有品牌都进入账号主集；新增品牌只需加 families 规则。
        self.account_focus_families = {key for key, _label, _pattern in self.families if key != "other"}
        # 关键词比价：品牌可看分类+标题，其余只看标题，避免分类营销词污染。
        self.keyword_rules: list[tuple[str, str, str, re.Pattern]] = []
        for rule in catalog.get("keywords") or []:
            group = str(rule.get("group") or "other")
            key = str(rule["key"])
            label = str(rule.get("label") or key)
            self.keyword_rules.append((group, key, label, re.compile(rule["pattern"], re.I)))

    @staticmethod
    def _compile_rules(rules) -> list[tuple[str, str, re.Pattern]]:
        compiled: list[tuple[str, str, re.Pattern]] = []
        for rule in rules or []:
            compiled.append(
                (
                    str(rule["key"]),
                    str(rule.get("label", rule["key"])),
                    re.compile(rule["pattern"], re.I),
                )
            )
        return compiled

    # ---------- API 模型 ----------
    def is_mainstream_model(self, vendor: str, model_id: str, model_type: str) -> bool:
        if vendor not in self.focus_vendors:
            return False
        if model_type not in self.focus_types:
            return False
        return not any(pattern.search(model_id) for pattern in self.exclude_patterns)

    def vendor_label(self, vendor: str | None) -> str:
        vendor = vendor or "Unknown"
        return self.vendor_labels.get(vendor, vendor)

    def effective_prices(
        self, base_prices: dict[str, Any], multiplier: float
    ) -> dict[str, float | None]:
        result: dict[str, float | None] = {}
        for key in TOKEN_FIELDS:
            value = to_float(base_prices.get(key))
            result[key] = safe_round(value * multiplier) if value is not None else None
        return result

    # ---------- 账号/会员/充值卡 ----------
    def classify_listing(self, name: str, category: str = "") -> str:
        text = f"{category} {name}"
        if any(p.search(text) for p in self.service_patterns):
            return "service"
        # “成品号（已接码质保首登）”是带接码福利的账号商品；只有标题缺少交付/会员信号时，
        # “接码/扫码认证”才判为单独服务。
        if any(p.search(text) for p in self.soft_service_patterns) and not self.account_signal_re.search(
            clean_text(name)
        ):
            return "service"
        if any(p.search(text) for p in self.credit_patterns):
            return "api_credit"
        return "account"

    def extract_keywords(
        self, name: str, category: str, fields: dict[str, Any]
    ) -> list[dict[str, str]]:
        title = self._sanitize_title(clean_text(name))
        full_text = clean_text(f"{category} {title}")
        result: list[dict[str, str]] = []
        seen: set[str] = set()

        def add(key: str, label: str, group: str) -> None:
            if key in seen:
                return
            seen.add(key)
            result.append(
                {
                    "key": key,
                    "label": label,
                    "group": group,
                    "group_label": KEYWORD_GROUPS.get(group, group),
                }
            )

        brand_matched = False
        for group, key, label, pattern in self.keyword_rules:
            if group == "brand":
                if pattern.search(title):
                    add(f"{group}:{key}", label, group)
                    brand_matched = True
            elif pattern.search(title):
                add(f"{group}:{key}", label, group)
        # 标题中完全没有品牌时才用分类兜底（例如“学生认证成品号”靠分类 Gemini 学生认证识别）；
        # 分类里常混写多个品牌（如“Gork/Claude”“gmail邮箱/gemini”），不能覆盖标题品牌。
        if not brand_matched and clean_text(category):
            for group, key, label, pattern in self.keyword_rules:
                if group == "brand" and pattern.search(clean_text(category)):
                    add(f"{group}:{key}", label, group)
        plan_key = str(fields.get("plan_key") or "")
        if plan_key and plan_key != "unknown":
            add(f"plan:{plan_key}", str(fields.get("plan_label") or plan_key), "plan")
        duration = fields.get("duration_months")
        if isinstance(duration, (int, float)) and duration > 0:
            add(f"duration:{duration:g}", duration_keyword_label(float(duration)), "duration")
        return result

    def _first_rule(self, rules, text: str, *, skip_other: bool = False) -> tuple[str, str] | None:
        for key, label, pattern in rules:
            if skip_other and key == "other":
                continue
            if pattern.search(text):
                return key, label
        return None

    @staticmethod
    def _first_rule_by_position(rules, text: str) -> tuple[str, str] | None:
        """按最早出现位置取套餐词：GO会员…退款plus 应归 GO，而不是末尾营销词 plus。"""
        best: tuple[str, str] | None = None
        best_pos: int | None = None
        best_order = 10**9
        for order, (key, label, pattern) in enumerate(rules):
            m = pattern.search(text)
            if not m:
                continue
            pos = m.start()
            if best is None or pos < best_pos or (pos == best_pos and order < best_order):
                best, best_pos, best_order = (key, label), pos, order
        return best

    def extract_duration(self, text: str) -> float | None:
        # “1-3 个月”这类区间无法确定实际时长，宁可不折算，也不取端点造成误判。
        if self.ambiguous_duration_re.search(text):
            return None
        for pattern, multiplier in self.duration_rules:
            for m in pattern.finditer(text):
                # “活满 1 个月”“质保一个月”是售后/留存描述，不是商品时长；跳过该命中。
                prefix = text[max(0, m.start() - 8) : m.start()]
                if self.duration_context_re.search(prefix):
                    continue
                if m.groups():
                    value = parse_number_like(m.group(1))
                    if value is None:
                        continue
                    return value * multiplier
                return float(multiplier)
        return None

    def _sanitize_title(self, title: str) -> str:
        # “(充你的号 不是成品号)”里的否定句不应被识别成“成品号”。
        return clean_text(self.negated_finished_re.sub("", title))

    def _family_for(self, title: str, category: str) -> tuple[str, str]:
        hit = self._first_rule(self.families, title, skip_other=True)
        if hit:
            return hit
        cat = clean_text(category)
        if cat:
            for key, pattern in self.category_family_hints:
                if pattern.search(cat):
                    return key, self.family_labels.get(key, key)
            hit = self._first_rule(self.families, cat, skip_other=True)
            if hit:
                return hit
        return "other", self.family_labels.get("other", "其他/未识别")

    def _classify_form(
        self, title: str, hint_tags: list[str] | None = None
    ) -> tuple[str, str]:
        """按“到账形态优先”的顺序判定 form_key：成品账号 / 代充直充 / 兑换卡密。"""
        title = self._sanitize_title(title)
        tags = [clean_text(t).lower() for t in (hint_tags or []) if clean_text(t)]

        def label(key: str) -> str:
            return self.form_labels.get(key, key)

        def has_hint(hints: set[str]) -> bool:
            return any(any(h in tag or tag in h for h in hints) for tag in tags)

        # 已经明确是成品交付的，即使标题写“官方直充成品账号”也归成品号。
        if self.hard_finished_re.search(title):
            return "finished", label("finished")
        if tags and has_hint(self.hint_finished_tags):
            return "finished", label("finished")
        # 没有成品信号时，看充值/兑换信号；平台交付标签（如 xiaocao 的“卡充”）只作辅助。
        if self.self_topup_re.search(title) or (tags and has_hint(self.hint_self_topup_tags)):
            if self.card_re.search(title):
                return "cdk", label("cdk")
            return "topup", label("topup")
        if self.account_only_re.search(title):
            return "finished", label("finished")
        return "other", label("other")

    def extract_account_fields(
        self, name: str, category: str = "", hint_tags: list[str] | None = None
    ) -> dict[str, Any]:
        # 分类常出现“GPT（pro额度翻倍）”这类营销词：品牌可以看分类+标题，
        # 但套餐/形态/时长/版本只看商品标题，避免分类里的 pro 污染实际是 Plus/GO 的商品。
        title = self._sanitize_title(clean_text(name))
        # 品牌先看标题；标题没有品牌才用分类兜底。分类字段有时会混写多个品牌或非 AI 类目。
        family = self._family_for(title, category)
        plan = self._first_rule_by_position(self.plans, title) or ("unknown", "未识别")
        form = self._classify_form(title, hint_tags)
        variant = self._first_rule(self.variants, title) or ("", "")
        duration = self.extract_duration(title)
        family_key, family_label = family
        plan_key, plan_label = plan
        form_key, form_label = form
        delivery_mode = (
            "finished"
            if form_key == "finished"
            else "self_topup"
            if form_key in ("topup", "cdk")
            else "unknown"
        )
        variant_key, variant_label = variant
        comparable = (
            family_key in self.comparable_families
            and plan_key != "unknown"
            and form_key not in ("other", "")
            and duration is not None
        )
        bucket = ""
        if comparable:
            bucket = "|".join(
                [family_key, plan_key, form_key, f"{duration:g}m", variant_key or "std"]
            )
        tags: list[str] = []
        if variant_label:
            tags.append(variant_label)
        if duration is not None:
            tags.append(f"{duration:g} 个月")
        if comparable:
            tags.append("可同类比较")
        return {
            "family_key": family_key,
            "family_label": family_label,
            "plan_key": plan_key,
            "plan_label": plan_label,
            "form_key": form_key,
            "form_label": form_label,
            "delivery_mode": delivery_mode,
            "variant_key": variant_key,
            "variant_label": variant_label,
            "duration_months": duration,
            "comparable": comparable,
            "bucket": bucket,
            "tags": tags,
        }

    def build_listing_offer(
        self,
        *,
        external_id: str,
        name: str,
        category: str = "",
        price: Any,
        currency: str = "CNY",
        url: str = "",
        available: bool | None = None,
        stock: str = "",
        extra: dict[str, Any] | None = None,
        hint_tags: list[str] | None = None,
    ) -> dict[str, Any]:
        name = clean_text(name) or str(external_id)
        category = clean_text(category)
        kind = self.classify_listing(name, category)
        price_num = to_float(price)
        offer: dict[str, Any] = {
            "external_id": str(external_id),
            "name": name,
            "category": category,
            "kind": kind,
            "url": url,
            "currency": currency or "CNY",
            "price": price_num,
            "list_price": price_num,
            "price_unit": "per_item",
            "available": available,
            "stock": clean_text(stock),
            "tags": [],
            "keywords": [],
            "extra": dict(extra or {}),
        }
        if kind == "api_credit":
            m = self.face_value_re.search(name)
            face_value = to_float(m.group(1)) if m else None
            offer.update(
                {
                    "price_unit": "per_card",
                    "face_value": face_value,
                    "comparable": False,
                    "bucket": "",
                    "tags": ["面值可换算"] if face_value else ["面值未明"],
                }
            )
        elif kind == "account":
            offer.update(self.extract_account_fields(name, category, hint_tags))
            offer["price_unit"] = "per_account"
            offer["keywords"] = self.extract_keywords(name, category, offer)
            if offer.get("family_key") not in self.account_focus_families:
                # 邮箱、Telegram 等未识别为已配置品牌的账号仍单独计入 other。
                offer["kind"] = "other"
                offer["comparable"] = False
                offer["bucket"] = ""
        else:
            offer.update(
                {
                    "price_unit": "per_item",
                    "comparable": False,
                    "bucket": "",
                    "service": True,
                }
            )
        return offer
