"""Read DeepSeek's official monetary API balances."""

import http.client
import json
import os
import re
from decimal import Decimal
from urllib import error, request

from .accounts import window_id
from .extra_quota import _RefuseRedirect
from .minimax_credentials import ProtectedCredentials


BALANCE_URL = "https://api.deepseek.com/user/balance"
CURRENCIES = {"CNY": ("人民币", "¥"), "USD": ("美元", "$")}
BALANCES = (("total_balance", "可用余额"), ("granted_balance", "赠金余额"), ("topped_up_balance", "充值余额"))


def validated_key(key):
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,4096}", key.strip()):
        raise ValueError("请填写完整的 DeepSeek API Key")
    return key.strip()


class DeepSeekCredentials(ProtectedCredentials):
    def __init__(self, directory):
        super().__init__(directory, "deepseek")

    def get(self):
        values = self._read()
        if values is None:
            return None
        try:
            return validated_key(values["key"])
        except (ValueError, KeyError, TypeError):
            raise OSError("本地 DeepSeek 密钥内容无效，请重新连接") from None

    def save(self, key):
        self._write({"key": validated_key(key)})


def balance_readings(result):
    if not isinstance(result, dict) or type(result.get("is_available")) is not bool:
        raise ValueError("DeepSeek 返回的余额状态无效")
    balances = result.get("balance_infos")
    if not isinstance(balances, list) or not balances:
        raise ValueError("DeepSeek 没有返回币种余额，请检查开放平台账户")
    readings = {}
    seen = set()
    availability = "API 可用" if result["is_available"] else "余额不足"
    for row in balances:
        currency = row.get("currency") if isinstance(row, dict) else None
        if not isinstance(currency, str) or currency not in CURRENCIES or currency in seen:
            raise ValueError("DeepSeek 返回的币种余额无效")
        seen.add(currency)
        group, symbol = CURRENCIES[currency]
        for field, label in BALANCES:
            amount = row.get(field)
            if not isinstance(amount, str) or not re.fullmatch(r"-?[0-9]{1,24}(?:\.[0-9]{1,24})?", amount):
                raise ValueError("DeepSeek 返回的金额格式无效")
            integer, _, fraction = format(Decimal(amount), "f").partition(".")
            value = symbol + integer + "." + fraction.rstrip("0").ljust(2, "0")
            readings[f"deepseek_{currency.lower()}_{field}"] = {
                "window_id": window_id("deepseek", currency, field),
                "group": group if len(balances) > 1 else "", "window_label": label,
                "display_text": value, "plan": availability, "status": availability,
            }
    for currency in CURRENCIES.keys() - seen:
        readings[f"deepseek_{currency.lower()}_total_balance"] = {"status": f"账号未返回{CURRENCIES[currency][0]}余额"}
    return readings


def fetch_balance(key):
    req = request.Request(BALANCE_URL, headers={"Authorization": "Bearer " + validated_key(key),
                                                "Accept": "application/json"})
    try:
        with request.build_opener(_RefuseRedirect()).open(req, timeout=10) as response:
            result = json.loads(response.read(65536))
    except error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ValueError("DeepSeek 拒绝了此密钥，请核对开放平台的 API Key") from None
        if exc.code == 429:
            raise OSError("DeepSeek 查询过于频繁，请稍后再试") from None
        raise OSError("DeepSeek 余额服务暂时无法访问，请稍后重试") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise OSError("未能读取 DeepSeek 余额，请检查网络后重试") from None
    return balance_readings(result)


def read_balance(saved):
    key = saved or os.environ.get("DEEPSEEK_API_KEY", "").strip()
    message = "请在电脑端的 AI 额度配置中连接 DeepSeek"
    if key:
        try:
            return fetch_balance(key)
        except (OSError, ValueError) as exc:
            message = str(exc)
    return {f"deepseek_{currency.lower()}_total_balance": {"status": message} for currency in CURRENCIES}
