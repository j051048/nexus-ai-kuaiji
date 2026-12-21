from types import MappingProxyType

from .contracts import Effect, Observation, ReadInput, ToolSpec


def register(specs: list[ToolSpec], effect: Effect, expected, *, input_type=ReadInput):
    result = {}
    for entry in specs:
        if (
            not entry.name
            or entry.name in result
            or not callable(entry.handler)
            or entry.capability not in {"read", "review", "edit"}
            or entry.effect is not effect
            or not entry.scenario
            or entry.version < 1
            or entry.max_rows < 1
            or not 0 < entry.timeout_seconds <= 5
        ):
            raise ValueError(f"无效或重复的工具注册项 {entry.name}")
        if effect is Effect.READ and (
            entry.input_model is not input_type
            or entry.output_model is not Observation
            or not entry.fields
            or not entry.dependencies
            or entry.capability
            != (
                "read"
                if (entry.scenario, entry.name)
                in {("settlement", "settlement.diff"), ("tplus_receipt", "tplus.receipt")}
                else "review"
            )
        ):
            raise ValueError("调查工具缺少只读契约")
        result[entry.name] = entry
    if set(result) != set(expected):
        raise ValueError("工具注册与发布清单不一致")
    return MappingProxyType(result)
