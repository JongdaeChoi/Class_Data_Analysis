DEFAULT_OPENAI_MODEL = "gpt-5.4-mini"
OPENAI_MODELS = (DEFAULT_OPENAI_MODEL, "gpt-6-luna", "gpt-6.1-sol")


def generate_openai_report(evidence, api_key, *, model=DEFAULT_OPENAI_MODEL, effort=None):
    from report_generation import generate_openai_report as generate

    return generate(evidence, api_key, model=model, effort=effort)
