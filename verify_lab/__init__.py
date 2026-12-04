"""裕刻独立核对实验室（verify_lab）。

本包是发布值守侧的独立复验工具：
- ``spec_oracle`` 只依据 PROJECT_SPEC.md 的核算边界重新实现一套有理数参照；
- ``api_client`` 通过真实 HTTP 接口（与浏览器同源的生产服务）读取现有接口结论；
- ``worlds`` 造小规模但完整的请求世界（契约 + 累计点 + 名册 + 豁免）；
- ``enumerate`` 做归因网格/事件位置枚举与日常快速抽样；
- ``diff`` 把接口响应与独立参照逐项对照并产出可定位线索；
- ``shrink`` 把差错缩小成最小可复演世界。

运行：``python3 -m verify_lab daily``
"""

__version__ = "1.0.0"
