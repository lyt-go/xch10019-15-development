"""装备管理领域服务：按实物编号登记库房件，消费佩戴领用凭据并登记实物占用。

占用归属同一时点只有一个有效值：库房 / 库房·保管人 / 追踪设备X·负责人 / 维修。
仓库员据占用归属确认领用、待交回或可直接送修；冲突时回执写清保管方与后续动作。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

EQUIPMENT_MODULE = "equipment_mgmt"
TRACKING_MODULE = "tracking_device"

HOLDER_WAREHOUSE = "库房"
HOLDER_REPAIR = "维修"


def equipment_rows() -> list[dict[str, Any]]:
    return store.rows(EQUIPMENT_MODULE)


def find_equipment_by_serial(serial: str) -> dict[str, Any] | None:
    """佩戴领用凭据只认与设备档案绑定的同一实体件，按实物编号精确匹配。"""
    return next(
        (row for row in equipment_rows() if str(row.get("实物编号") or "") == serial),
        None,
    )


def find_equipment_by_voucher(voucher_no: str) -> dict[str, Any] | None:
    return next(
        (row for row in equipment_rows() if str(row.get("领用凭据") or "") == voucher_no),
        None,
    )


def holder_of(item: dict[str, Any]) -> str:
    return str(item.get("占用归属") or HOLDER_WAREHOUSE)


def serial_of(item: dict[str, Any]) -> str:
    return str(item.get("实物编号") or "未登记实物编号")


def is_claimable(item: dict[str, Any]) -> bool:
    """只有在库且归库房保管的实物才可领用；已部署的实物库房不可再领。"""
    return item.get("status") == "在库" and holder_of(item) == HOLDER_WAREHOUSE


def next_actions_for(item: dict[str, Any]) -> list[str]:
    status = item.get("status")
    if status == "待维修":
        return ["完成维修"]
    if status == "在库" and holder_of(item) == HOLDER_WAREHOUSE:
        return ["确认领用", "报修处理"]
    if status in ("已领用", "待交回"):
        return ["归还登记"]
    return []


class EquipmentMgmtService(BaseModuleService):
    MODULE = EQUIPMENT_MODULE
    ENTITY = "装备档案"
    OPERATION_TERM = "确认领用"
    ACTION_HOLD = None
    LIST_FIELDS = ["装备名称", "装备类型", "实物编号", "购入日期", "使用状态", "保管人",
                   "存放位置", "上次维护", "占用归属", "领用凭据", "备注说明"]
    REQUIRED_FIELDS = ["装备名称", "装备类型", "购入日期"]
    SYSTEM_FIELDS = {"占用归属": HOLDER_WAREHOUSE, "领用凭据": ""}
    STATUS_ORDER = ["在库", "已领用", "待交回", "待维修"]
    ACTION_RULES = {"确认领用": "已领用", "归还登记": "在库", "报修处理": "待维修", "完成维修": "在库"}
    NEGATIVE_ACTIONS = []

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        item = store.find(self.MODULE, entry_id)
        if item is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        handler = {
            "确认领用": self._claim,
            "归还登记": self._return,
            "报修处理": self._repair,
            "完成维修": self._repair_done,
        }.get(action)
        if handler is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        return handler(item)

    def _claim(self, item: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        serial = serial_of(item)
        if is_claimable(item):
            keeper = str(item.get("保管人") or "仓库员")
            item["status"] = "已领用"
            item["占用归属"] = f"库房·{keeper}"
            item["pending"] = True
            item["abnormal"] = False
            return item, (
                f"确认领用成功：实物「{serial}」归{item['占用归属']}保管，库房该件已锁定。"
                f"后续可执行：归还登记。"
            )
        return None, self._conflict_receipt("确认领用", item)

    def _return(self, item: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        serial = serial_of(item)
        status = item.get("status")
        holder = holder_of(item)
        if status in ("已领用", "待交回"):
            voucher_no = str(item.get("领用凭据") or "")
            if holder.startswith("追踪设备") and voucher_no:
                device = next(
                    (row for row in store.rows(TRACKING_MODULE)
                     if str(row.get("领用凭据") or "") == voucher_no),
                    None,
                )
                if device is not None and device.get("status") in ("已部署", "信号正常"):
                    return None, (
                        f"归还登记失败：实物「{serial}」仍由{holder}部署使用"
                        f"（佩戴领用凭据 {voucher_no}），设备尚未回收，库房不能提前收回；"
                        f"本次归还未登记。后续可执行：在追踪设备执行回收设备。"
                    )
            item["status"] = "在库"
            item["占用归属"] = HOLDER_WAREHOUSE
            item["pending"] = True
            item["abnormal"] = False
            return item, (
                f"归还登记成功：实物「{serial}」已由{holder}交回，归库房保管。"
                f"后续可执行：确认领用、报修处理。"
            )
        if status == "待维修":
            return None, (
                f"归还登记失败：实物「{serial}」归维修保管，维修完成后自动入库。"
                f"后续可执行：完成维修。"
            )
        return None, (
            f"归还登记失败：实物「{serial}」在库，无需归还。"
            f"后续可执行：确认领用、报修处理。"
        )

    def _repair(self, item: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        serial = serial_of(item)
        if is_claimable(item):
            item["status"] = "待维修"
            item["占用归属"] = HOLDER_REPAIR
            item["pending"] = False
            item["abnormal"] = False
            return item, (
                f"报修处理成功：实物「{serial}」已转待维修，归维修保管；"
                f"维修期间库房不可领用、设备不可部署。后续可执行：完成维修。"
            )
        holder = holder_of(item)
        if item.get("status") == "待维修" or holder == HOLDER_REPAIR:
            return None, (
                f"报修处理失败：实物「{serial}」的报修申请已受理，归维修保管，请勿重复报修。"
                f"后续可执行：完成维修。"
            )
        if holder.startswith("追踪设备"):
            voucher_no = str(item.get("领用凭据") or "")
            return None, (
                f"报修处理失败：实物「{serial}」的确认部署已生效"
                f"（佩戴领用凭据 {voucher_no}），实物归{holder}保管，部署在先；"
                f"本次报修未受理。后续可执行：待设备回收并归还入库后再报修。"
            )
        return None, self._conflict_receipt("报修处理", item)

    def _repair_done(self, item: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        serial = serial_of(item)
        if item.get("status") == "待维修":
            item["status"] = "在库"
            item["占用归属"] = HOLDER_WAREHOUSE
            item["pending"] = True
            item["abnormal"] = False
            return item, (
                f"完成维修成功：实物「{serial}」维修完成已入库，归库房保管。"
                f"后续可执行：确认领用、报修处理。"
            )
        return None, (
            f"完成维修失败：实物「{serial}」当前状态为「{item.get('status')}」，不在维修中。"
            f"后续可执行：{'、'.join(next_actions_for(item)) or '无'}。"
        )

    @staticmethod
    def _conflict_receipt(action: str, item: dict[str, Any]) -> str:
        """冲突回执：写清已生效的操作、实物归谁保管、后续可执行的动作。"""
        serial = serial_of(item)
        holder = holder_of(item)
        voucher_no = str(item.get("领用凭据") or "")
        if holder == HOLDER_REPAIR or item.get("status") == "待维修":
            cause = f"实物「{serial}」的报修申请已受理，归维修保管"
        elif holder != HOLDER_WAREHOUSE:
            via = f"（佩戴领用凭据 {voucher_no}）" if voucher_no else ""
            cause = f"实物「{serial}」已由{holder}领用{via}，实物归{holder}保管"
        else:
            cause = f"实物「{serial}」当前状态为「{item.get('status')}」，归库房保管"
        nexts = "、".join(next_actions_for(item)) or "无"
        return (
            f"{action}失败：{cause}，同一时点只有一个有效占用归属；"
            f"本次{action}未执行。后续可执行：{nexts}。"
        )
