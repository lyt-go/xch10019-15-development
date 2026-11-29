"""追踪设备领域服务：确认部署须凭仓库实物开具佩戴领用凭据。

设备档案用实物编号绑定库房中的同一实体件；确认部署与装备领用在同一事务内
完成，设备已部署的实物库房不可再领。未绑定仓库件的历史部署按原记录查阅，
读取时单独标出待核对。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.services.equipment_mgmt import (
    EQUIPMENT_MODULE,
    HOLDER_REPAIR,
    HOLDER_WAREHOUSE,
    find_equipment_by_serial,
    find_equipment_by_voucher,
    holder_of,
    is_claimable,
)
from app.services.wear_voucher import VOUCHER_MODULE, find_voucher_by_no, voucher_rows
from app.store import store


class TrackingDeviceService(BaseModuleService):
    MODULE = "tracking_device"
    ENTITY = "设备档案"
    OPERATION_TERM = "确认部署"
    ACTION_HOLD = None
    LIST_FIELDS = ["设备编号", "设备类型", "佩戴对象", "信号频率", "电池续航", "部署日期",
                   "负责人", "实物编号", "领用凭据", "核对状态", "备注说明"]
    REQUIRED_FIELDS = ["设备编号", "设备类型", "佩戴对象"]
    SYSTEM_FIELDS = {"领用凭据": "", "核对状态": ""}
    STATUS_ORDER = ["待部署", "已部署", "信号正常", "已回收"]
    ACTION_RULES = {"确认部署": "已部署", "标记正常": "信号正常", "回收设备": "已回收"}
    ACTION_GUARDS = {"标记正常": ("已部署",)}
    NEGATIVE_ACTIONS: list[str] = []

    def derive(self, row: dict[str, Any]) -> dict[str, Any]:
        """历史部署未绑定仓库件的，读取时单独标出待核对，原记录不变。"""
        row = dict(row)
        if row.get("status") in ("已部署", "信号正常"):
            voucher_no = str(row.get("领用凭据") or "")
            row["核对状态"] = f"已核对·{voucher_no}" if voucher_no else "待核对·未绑定仓库件"
        else:
            row["核对状态"] = "—"
        return row

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action in ("确认部署", "回收设备"):
            # 部署与领用同生同灭：设备、装备、凭据三个模块一次事务提交。
            with store.edit_modules(self.MODULE, EQUIPMENT_MODULE, VOUCHER_MODULE):
                return self._run_action(entry_id, action)
        return super().run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "确认部署":
            return self._confirm_deploy(entry_id)
        if action == "回收设备":
            return self._recycle(entry_id)
        return super()._run_action(entry_id, action)

    def _confirm_deploy(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        status = entry.get("status")
        if status != "待部署":
            return None, (
                f"确认部署失败：设备当前状态为「{status}」，仅待部署设备可确认部署；"
                f"本次部署未执行。"
            )
        serial = str(entry.get("实物编号") or "").strip()
        if not serial:
            entry["status"] = "已部署"
            entry["pending"] = True
            entry["abnormal"] = False
            return entry, (
                "确认部署成功（历史模式）：设备未绑定仓库实物，按原记录部署并单独标出待核对。"
                "后续可执行：标记正常、回收设备；如需实物校验请先绑定实物编号。"
            )
        item = find_equipment_by_serial(serial)
        if item is None:
            return None, (
                f"确认部署失败：仓库中不存在实物编号「{serial}」的装备；佩戴领用凭据只接受"
                f"与设备档案绑定的同一实体件，同型号实物不能代领。后续可执行：在装备管理"
                f"登记该实物，或修正设备档案绑定的实物编号。"
            )
        holder = holder_of(item)
        if item.get("status") == "待维修" or holder == HOLDER_REPAIR:
            return None, (
                f"确认部署失败：实物「{serial}」的报修申请已受理（待维修），实物归维修保管，"
                f"报修在先；本次部署未执行。后续可执行：待完成维修恢复在库后重新确认部署，"
                f"或为设备改绑其他实物编号。"
            )
        if not is_claimable(item):
            voucher_no = str(item.get("领用凭据") or "")
            via = f"（佩戴领用凭据 {voucher_no}）" if voucher_no else ""
            return None, (
                f"确认部署失败：实物「{serial}」已由{holder}领用{via}，实物归{holder}保管，"
                f"同一时点只有一个有效占用归属；本次部署未执行。后续可执行：待归还入库后"
                f"重新确认部署，或为设备改绑其他实物编号。"
            )
        keeper = str(entry.get("负责人") or "负责人")
        voucher_no = self._issue_voucher(entry, item)
        item["status"] = "已领用"
        item["占用归属"] = f"追踪设备{entry.get('设备编号')}·{keeper}"
        item["领用凭据"] = voucher_no
        item["pending"] = True
        item["abnormal"] = False
        entry["status"] = "已部署"
        entry["领用凭据"] = voucher_no
        entry["pending"] = True
        entry["abnormal"] = False
        return entry, (
            f"确认部署成功：已开具佩戴领用凭据 {voucher_no} 并由装备管理消费登记实物占用；"
            f"实物「{serial}」归{keeper}（设备 {entry.get('设备编号')}）保管，库房不可再领该件。"
            f"后续可执行：标记正常、回收设备。"
        )

    def _recycle(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") not in ("已部署", "信号正常"):
            return None, (
                f"回收设备失败：设备当前状态为「{entry.get('status')}」，"
                f"仅已部署或信号正常的设备可回收；本次回收未执行。"
            )
        voucher_no = str(entry.get("领用凭据") or "")
        entry["status"] = "已回收"
        entry["pending"] = False
        entry["abnormal"] = False
        if not voucher_no:
            return entry, "回收设备成功：设备未绑定仓库实物（历史记录），无凭据需要核销。"
        voucher = find_voucher_by_no(voucher_no)
        if voucher is not None:
            voucher["status"] = "已核销"
            voucher["交付结果"] = f"{voucher.get('交付结果', '')}；已核销·设备回收"
            voucher["pending"] = False
        item = find_equipment_by_voucher(voucher_no)
        serial = str(entry.get("实物编号") or "")
        if item is not None:
            serial = str(item.get("实物编号") or serial)
            item["status"] = "待交回"
            item["占用归属"] = HOLDER_WAREHOUSE
            item["pending"] = True
            item["abnormal"] = False
        return entry, (
            f"回收设备成功：佩戴领用凭据 {voucher_no} 已核销，实物「{serial}」待交回库房。"
            f"后续可执行：仓库员在装备管理执行归还登记。"
        )

    @staticmethod
    def _issue_voucher(entry: dict[str, Any], item: dict[str, Any]) -> str:
        """开具佩戴领用凭据；装备管理在同一事务内消费凭据并登记实物占用。"""
        rows = voucher_rows()
        next_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        voucher_no = f"PZ-{next_id:04d}"
        rows.append({
            "id": next_id,
            "status": "已消费",
            "pending": False,
            "abnormal": False,
            "凭据编号": voucher_no,
            "设备编号": entry.get("设备编号"),
            "实物编号": item.get("实物编号"),
            "装备名称": item.get("装备名称"),
            "保管人": entry.get("负责人"),
            "交付时间": date.today().isoformat(),
            "交付结果": "已开具并消费·装备管理已登记实物占用",
            "备注说明": "",
        })
        return voucher_no
