"""配置面契约：Settings 字段/类型/默认值 + 路径常量结构 + 派生属性行为。

重构不变量：env 名与默认值（`.env.example` 即键位清单）、全部阈值/权重/TTL、
数据目录布局不可变。字段改名 = 所有用户 env 失效 = 行为变更。
"""
from __future__ import annotations

from app.config import CHECKPOINT_DB_PATH, DATA_DIR, DB_PATH, DOCIR_DIR, UPLOAD_DIR, Settings


def _settings_snapshot() -> dict:
    fields = {}
    for name, f in Settings.model_fields.items():
        fields[name] = {"type": str(f.annotation), "default": jsonable(f.default)}
    return {"fields": fields,
            "field_order": list(Settings.model_fields)}


def jsonable(v):
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def _paths_snapshot() -> dict:
    return {"data_dir_is_root": DATA_DIR.name == "data" or DATA_DIR.parent.name != "",
            "uploads": UPLOAD_DIR.name, "docir": DOCIR_DIR.name,
            "db": DB_PATH.name, "checkpoints": CHECKPOINT_DB_PATH.name,
            "db_under_data": DB_PATH.parent == DATA_DIR,
            "uploads_under_data": UPLOAD_DIR.parent == DATA_DIR,
            "docir_under_data": DOCIR_DIR.parent == DATA_DIR,
            "ckpt_under_data": CHECKPOINT_DB_PATH.parent == DATA_DIR}


def test_settings_fields_contract():
    from golden_store import assert_golden
    assert_golden("config.json", _settings_snapshot())


def test_data_dir_layout():
    from golden_store import assert_golden
    assert_golden("paths.json", _paths_snapshot())


def test_derived_properties_semantics():
    """派生属性的三条判定语义（与 .env 键位联动，重构不得改变）。"""
    s = Settings(llm_provider="", deepseek_api_key="", minimax_api_key="",
                 llm_base_url="", llm_api_key="", embedding_backend="off")
    assert s.llm_endpoint is None
    assert s.dense_enabled is False
    s2 = Settings(llm_provider="deepseek", deepseek_api_key="k", llm_model="",
                  embedding_backend="api", embedding_api_key="")
    assert s2.llm_endpoint == ("https://api.deepseek.com", "k", "deepseek-chat")
    assert s2.dense_enabled is False      # api 后端但无 embedding key → 关
    s3 = Settings(embedding_backend="local")
    assert s3.dense_enabled is True
