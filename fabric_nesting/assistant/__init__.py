"""铺布调整助手（Fabric Lay Adjustment Assistant）。

在既有多层轮廓 census 引擎之上增加补铺决策层：

* :mod:`fabric_nesting.assistant.domain` —— 款式 BOM（左/右/中片）、
  20 份已确认可补齐的复核订单、现场余宽条带与仓库余卷台账模型；
* :mod:`fabric_nesting.assistant.sets` —— 严格成套核算：BOM 全部件配齐
  才算一套，落单孤立左片不得充套；
* :mod:`fabric_nesting.assistant.packing` —— 确定性几何试排：30 种策略
  生成锁定摆位，实际可裁件数一律由原生多层引擎
  (:func:`fabric_nesting.native.native_batch`) 算出；
* :mod:`fabric_nesting.assistant.reconcile` —— 锁定姿态后用逐片逐层核对
  轮廓边的参照版同步对账，左右件数 / 剩余布幅宽度严丝合缝，并量整批
  计算省时比例；
* :mod:`fabric_nesting.assistant.ledger` —— 余卷额度的冻结 / 撤签释放 /
  出库扣减状态机，撤签绝不扣额度；
* :mod:`fabric_nesting.assistant.server` —— 师傅用的预览 / 批准 / 撤签
  Web 界面与 HTTP API。

坐标单位统一为毫米（整数定点）：x 轴为布幅宽度方向，y 轴为铺布长度
方向，与 :mod:`fabric_nesting.geometry` 的精确整数谓词兼容。
"""

from .domain import (
    REVIEW_ORDERS,
    WORKSHOP_ROLLS,
    OrderCase,
    PieceKind,
    ShortageLine,
    StripSpec,
    Style,
    build_review_catalog,
    strip_polygon,
    safe_arena,
)
from .sets import SetPreview, count_complete_sets, preview_sets
from .packing import Plan, Strategy, generate_plans, build_plan_flat
from .ledger import RollQuotaLedger, Ticket, AssistantService
from .reconcile import ReviewReport, run_review

__all__ = [
    "REVIEW_ORDERS",
    "WORKSHOP_ROLLS",
    "OrderCase",
    "PieceKind",
    "ShortageLine",
    "StripSpec",
    "Style",
    "build_review_catalog",
    "strip_polygon",
    "safe_arena",
    "SetPreview",
    "count_complete_sets",
    "preview_sets",
    "Plan",
    "Strategy",
    "generate_plans",
    "build_plan_flat",
    "RollQuotaLedger",
    "Ticket",
    "AssistantService",
    "ReviewReport",
    "run_review",
]
