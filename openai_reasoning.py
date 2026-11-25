EFFORT_LEVELS = {
    "gpt-5.4-mini": ("none", "low", "medium", "high", "xhigh"),
    "gpt-6-luna": ("none", "low", "medium", "high", "xhigh", "max"),
    "gpt-6.1-sol": ("low", "medium", "high", "xhigh", "max"),
}

# The Responses API counts reasoning and visible output against the same limit.
OUTPUT_LIMITS = {"none": 1200, "low": 1200, "medium": 3000, "high": 6000, "xhigh": 10000, "max": 16000}


def default_effort(model):
    return "none" if model == "gpt-5.4-mini" else "low"


def reasoning_settings(model, effort):
    if effort is None:
        effort = default_effort(model)
    if effort not in EFFORT_LEVELS.get(model, OUTPUT_LIMITS):
        raise ValueError(f"{model}에서 사용할 수 있는 추론 수준을 선택해 주세요.")
    return effort, OUTPUT_LIMITS[effort]
