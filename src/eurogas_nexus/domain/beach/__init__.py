"""Gas bought at the beach: the desk as shipper at an entry point.

The upstream seller nominates its production; the desk takes the gas at a beach terminal's
entry point, holds the entry capacity (booked in stages), instructs the scheduling agent each
gas day and sells or balances at the hub. Costs are passed back to the seller as the contract
says. Everything here is pure and exact (Decimal in, Decimal out, no clock): the application
layer (``application/beach_delivery.py``) reads the records and states where each input came
from.

海滩交付：卖方提名产量，交易台作为托运方在入口点接气、分阶段订入口容量、指示调度代理，
并在枢纽出售或平衡；成本按合同转回卖方。本包为纯计算，不读时钟。
"""
