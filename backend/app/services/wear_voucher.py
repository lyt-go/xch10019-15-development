"""佩戴领用凭据领域服务：确认部署时开具，装备管理消费凭据并登记实物占用。

凭据是只读台账：状态流转由追踪设备服务在部署/回收的同一事务内推进，
管理员在追踪设备与装备管理两边按凭据编号核对同一项圈的交付结果。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

VOUCHER_MODULE = "wear_voucher"


def voucher_rows() -> list[dict[str, Any]]:
    return store.rows(VOUCHER_MODULE)


def find_voucher_by_no(voucher_no: str) -> dict[str, Any] | None:
    return next(
        (row for row in voucher_rows() if str(row.get("凭据编号") or "") == voucher_no),
        None,
    )


class WearVoucherService(BaseModuleService):
    MODULE = VOUCHER_MODULE
    ENTITY = "领用凭据"
    OPERATION_TERM = "开具凭据"
    ACTION_HOLD = None
    LIST_FIELDS = ["凭据编号", "设备编号", "实物编号", "装备名称", "保管人",
                   "交付时间", "交付结果", "备注说明"]
    REQUIRED_FIELDS = ["凭据编号", "设备编号", "实物编号"]
    STATUS_ORDER = ["已开具", "已消费", "已核销"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []
