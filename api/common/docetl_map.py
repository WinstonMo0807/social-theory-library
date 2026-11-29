"""Compatibility adapter for one exact, bounded map invocation.

Transport, schema validation, retries and token budgets belong to AIClient.
No DocETL dependency, second model, implicit cache or input truncation is added.
"""


def run_map(model, prompt, data, schema, invoke):
    if not isinstance(model, str) or not model or not isinstance(prompt, str):
        raise ValueError("模型身份或提示无效。")
    if not isinstance(data, str) or not isinstance(schema, dict):
        raise ValueError("输入须为已序列化的完整窗口和明确输出schema。")
    return invoke(prompt + "\n<source_data>" + data + "</source_data>")
