"""入库领域包（R3）：上传/解析管线/签名/去重/族聚类/版本/删除。

`app.jobs` 保留为队列门面并全量 re-export 本包符号——脚本与测试的
`jobs.<name>` 导入面（含私有名）不变，见 tests/contract/golden/import_surface.json。
"""
