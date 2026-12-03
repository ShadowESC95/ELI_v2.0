"""Every model is prompted in its own format, rendered from the template in its GGUF file.

The templates here are cut down from real ones (Gemma 4, Qwen3, SmolLM3, DeepSeek-R1) to the parts
that decide the format: turn markers, the system turn, the thinking switch and the reasoning field.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

import eli.cognition.gguf_inference as GI
from eli.cognition import chat_template as CT

GEMMA4 = (
    "{%- set enable_thinking = enable_thinking | default(false) -%}"
    "{{- bos_token -}}"
    "{%- set loop_messages = messages -%}"
    "{%- if enable_thinking or (messages and messages[0]['role'] == 'system') -%}"
    "{{- '<|turn>system\\n' -}}{%- if enable_thinking -%}{{- '<|think|>\\n' -}}{%- endif -%}"
    "{%- if messages[0]['role'] == 'system' -%}{{- messages[0]['content'] | trim -}}"
    "{%- set loop_messages = messages[1:] -%}{%- endif -%}{{- '<turn|>\\n' -}}{%- endif -%}"
    "{%- for message in loop_messages -%}"
    "{%- set role = 'model' if message['role'] == 'assistant' else message['role'] -%}"
    "{{- '<|turn>' + role + '\\n' -}}"
    "{%- set thinking_text = message.get('reasoning') or message.get('reasoning_content') -%}"
    "{%- if thinking_text -%}{{- '<|channel>thought\\n' + thinking_text + '\\n<channel|>' -}}{%- endif -%}"
    "{{- message['content'] | trim -}}{{- '<turn|>\\n' -}}"
    "{%- endfor -%}"
    "{%- if add_generation_prompt -%}{{- '<|turn>model\\n' -}}{%- endif -%}"
)

QWEN3 = (
    "{%- for message in messages -%}"
    "{%- if message.role == 'assistant' and message.reasoning_content -%}"
    "{{- '<|im_start|>assistant\\n<think>\\n' + message.reasoning_content + '\\n</think>\\n\\n' + message.content + '<|im_end|>\\n' -}}"
    "{%- else -%}{{- '<|im_start|>' + message.role + '\\n' + message.content + '<|im_end|>\\n' -}}{%- endif -%}"
    "{%- endfor -%}"
    "{%- if add_generation_prompt -%}{{- '<|im_start|>assistant\\n' -}}"
    "{%- if enable_thinking is defined and enable_thinking is false -%}{{- '<think>\\n\\n</think>\\n\\n' -}}{%- endif -%}"
    "{%- endif -%}"
)

NO_SYSTEM = (
    "{%- for message in messages -%}"
    "{%- if message['role'] == 'system' -%}{{- raise_exception('System role not supported') -}}{%- endif -%}"
    "{{- '<start_of_turn>' + message['role'] + '\\n' + message['content'] + '<end_of_turn>\\n' -}}"
    "{%- endfor -%}{%- if add_generation_prompt -%}{{- '<start_of_turn>model\\n' -}}{%- endif -%}"
)

GENERATION_TAG = (
    "{%- for message in messages -%}"
    "{%- if message.role == 'assistant' -%}{{- '<|im_start|>assistant\\n' -}}"
    "{% generation %}{{- message.content + '<|im_end|>\\n' -}}{% endgeneration %}"
    "{%- else -%}{{- '<|im_start|>' + message.role + '\\n' + message.content + '<|im_end|>\\n' -}}{%- endif -%}"
    "{%- endfor -%}{%- if add_generation_prompt -%}{{- '<|im_start|>assistant\\n' -}}{%- endif -%}"
)

R1_STYLE = (
    "{%- for message in messages -%}{{- '<|User|>' + message['content'] -}}{%- endfor -%}"
    "{%- if add_generation_prompt -%}{{- '<|Assistant|><think>\\n' -}}{%- endif -%}"
)

# An invented template whose system note sets the effort: each part of the model's turn is its own message ending <|end_message|>, reasoning and
# answer alike, the turn ends <|content_model_end_sampling|>, and a system note sets the thinking
# effort (0 to 0.99, 0.9 when not given); no generation prompt.
EFFORT_NOTE = (
    "{%- set effort_map = {'none': 0.0, 'low': 0.2, 'high': 0.9} -%}"
    "{%- set rtok = {'user': '<|message_user|>', 'assistant': '<|message_model|>', 'system': '<|message_system|>'} -%}"
    "{%- macro effort() -%}"
    "{%- set eff = reasoning_effort if reasoning_effort is defined and reasoning_effort is not none else 0.9 -%}"
    "{%- if eff is string -%}{%- if eff not in effort_map -%}{{- raise_exception('unknown effort') -}}{%- endif -%}"
    "{%- set num = effort_map[eff] -%}{%- else -%}{%- set num = eff | float -%}{%- endif -%}"
    "{%- if num < 0.0 or num > 0.99 -%}{{- raise_exception('effort out of range') -}}{%- endif -%}"
    "{{- '<|message_system|><|content_text|>Thinking effort level: ' -}}"
    "{%- if num == 0.0 -%}0{%- else -%}{{ num }}{%- endif -%}{{- '<|end_message|>' -}}"
    "{%- endmacro -%}"
    "{%- set state = namespace(said=false) -%}"
    "{%- for message in messages -%}"
    "{%- if not state.said and message.role != 'system' -%}{{- effort() -}}{%- set state.said = true -%}{%- endif -%}"
    "{%- if message.role == 'assistant' and message.reasoning_content is defined and message.reasoning_content -%}"
    "{{- rtok[message.role] ~ '<|content_thinking|>' ~ message.reasoning_content ~ '<|end_message|>' -}}{%- endif -%}"
    "{{- rtok[message.role] ~ '<|content_text|>' ~ message.content ~ '<|end_message|>' -}}"
    "{%- if message.role == 'assistant' -%}{{- '<|content_model_end_sampling|>' -}}{%- endif -%}"
    "{%- endfor -%}"
    "{%- if not state.said -%}{{- effort() -}}{%- endif -%}"
)

# gpt-oss: an effort printed as given (low, medium or high), the answer in its final channel.
GPT_OSS = (
    "{%- if reasoning_effort is not defined -%}{%- set reasoning_effort = 'medium' -%}{%- endif -%}"
    "{{- '<|start|>system<|message|>Reasoning: ' + reasoning_effort + '<|end|>' -}}"
    "{%- for message in messages -%}"
    "{%- if message.role == 'assistant' -%}"
    "{%- if message.thinking is defined and message.thinking -%}"
    "{{- '<|start|>assistant<|channel|>analysis<|message|>' + message.thinking + '<|end|>' -}}{%- endif -%}"
    "{{- '<|start|>assistant<|channel|>final<|message|>' + message.content + '<|return|>' -}}"
    "{%- else -%}{{- '<|start|>' + message.role + '<|message|>' + message.content + '<|end|>' -}}{%- endif -%}"
    "{%- endfor -%}"
    "{%- if add_generation_prompt -%}{{- '<|start|>assistant' -}}{%- endif -%}"
)


def _tpl(source):
    return CT.for_model(None, {"tokenizer.chat_template": source})


def test_gemma4_is_prompted_in_its_own_format_with_thinking_switched_by_its_template():
    t = _tpl(GEMMA4)
    assert t.reasoning == ("<|channel>thought", "<channel|>")
    assert t.turn_end == "<turn|>" and t.thinking_switch
    off = CT.render_prompt(t, "You are ELI.", "Morning", think=False)
    assert off == "<|turn>system\nYou are ELI.<turn|>\n<|turn>user\nMorning<turn|>\n<|turn>model\n"
    on = CT.render_prompt(t, "You are ELI.", "Morning", think=True)
    assert on.startswith("<|turn>system\n<|think|>\nYou are ELI.")
    assert "<start_of_turn>" not in off + on


def test_qwen3_reasoning_markers_come_from_its_template():
    t = _tpl(QWEN3)
    assert t.reasoning == ("<think>", "</think>")
    assert t.turn_end == "<|im_end|>"
    assert CT.render_prompt(t, "S", "hi", think=False).endswith("<|im_start|>assistant\n<think>\n\n</think>\n\n")
    assert CT.render_prompt(t, "S", "hi", think=True).endswith("<|im_start|>assistant\n")


def test_a_template_that_refuses_a_system_turn_gets_it_inside_the_user_turn():
    t = _tpl(NO_SYSTEM)
    assert t.folds_system
    out = CT.render_prompt(t, "You are ELI.", "hey", think=None)
    assert out == "<start_of_turn>user\nYou are ELI.\n\nhey<end_of_turn>\n<start_of_turn>model\n"


def test_the_generation_block_tag_renders_its_body():
    t = _tpl(GENERATION_TAG)
    assert t is not None and t.turn_end == "<|im_end|>"
    assert CT.render_prompt(t, "S", "hi", think=None).endswith("<|im_start|>assistant\n")


def test_reasoning_a_template_opens_itself_is_closed_when_not_wanted():
    t = _tpl(R1_STYLE)
    assert not t.thinking_switch
    assert CT.render_prompt(t, "", "hi", think=False).endswith("<|Assistant|><think>\n\n</think>\n\n")
    assert CT.render_prompt(t, "", "hi", think=True).endswith("<|Assistant|><think>\n")


def test_bos_is_left_to_llama_cpp_when_it_adds_it_itself():
    t = CT.Template(source="{{- bos_token -}}{{- messages[0]['content'] -}}", bos="<bos>", eos="",
                    strip_bos=True, thinking_switch=False, folds_system=False, reasoning=None, turn_end="")
    assert CT.render_prompt(t, "", "hi", think=None) == "hi"


def test_a_file_without_a_template_uses_the_family_formats():
    assert CT.for_model(None, {}) is None
    assert CT.for_model(None, {"tokenizer.chat_template": "{% if %}"}) is None


@pytest.fixture
def gemma_loaded():
    with patch.object(GI, "_gguf_model_metadata", return_value={"tokenizer.chat_template": GEMMA4,
                                                                "general.architecture": "gemma4"}):
        yield


def test_gguf_inference_prompts_gemma4_in_its_own_format(gemma_loaded, monkeypatch):
    monkeypatch.setenv("ELI_MODEL_THINK", "1")
    out = GI._prompt_for_call("You are ELI.", "Morning", structured=False, max_tokens=4096)
    assert out.startswith("<|turn>system\n<|think|>")
    quick = GI._prompt_for_call("You are ELI.", "Morning", structured=True, max_tokens=4096)
    assert "<|think|>" not in quick and quick.endswith("<|turn>model\n")
    assert "<turn|>" in CT.stop_markers()


def test_gemma4_reasoning_never_reaches_the_reply(gemma_loaded):
    GI._format_prompt("S", "hi")
    assert GI._strip_think_text("<|channel>thought\nPlan: greet.\n<channel|>Morning.") == "Morning."
    assert GI._strip_think_text("Plan: be brisk.\nDrafting...<channel|>Morning.") == "Morning."
    streamed = "".join(c["response"] for c in GI._strip_think_stream(
        [{"response": "<|channel>"}, {"response": "thought\nPlan"}, {"response": "\n<channel|>Morn"},
         {"response": "ing."}]))
    assert streamed == "Morning."


def test_a_thinking_effort_is_the_switch_and_off_opens_the_answer():
    """A template that thinks at 0.9 unless told otherwise, and ELI only knew enable_thinking:
    "hey pal" spent three calls of 256 tokens reasoning and never reached an answer."""
    t = _tpl(EFFORT_NOTE)
    assert t.think_control == ("reasoning_effort", 0) and t.thinking_switch
    assert t.reasoning == ("<|message_model|><|content_thinking|>", "<|end_message|><|message_model|><|content_text|>")
    off = CT.render_prompt(t, "S", "hey pal", think=False)
    assert "Thinking effort level: 0<" in off and off.endswith("<|message_model|><|content_text|>")
    on = CT.render_prompt(t, "S", "hey pal", think=True)
    assert "Thinking effort level: 0.9" in on and not on.endswith("<|content_text|>")


def test_an_effort_printed_as_given_is_set_to_its_lowest_name():
    t = _tpl(GPT_OSS)
    assert t.think_control == ("reasoning_effort", "low")
    off = CT.render_prompt(t, "S", "hi", think=False)
    assert "Reasoning: low" in off and off.endswith("<|start|>assistant<|channel|>final<|message|>")
    assert "Reasoning: medium" in CT.render_prompt(t, "S", "hi", think=True)


def test_a_turn_end_that_also_closes_the_reasoning_is_no_stop():
    """A template that ends its reasoning with <|end_message|> too: as a stop the reply ended where the
    reasoning did. Its end-of-generation token ends the turn."""
    noted = CT._discover(EFFORT_NOTE, "", "<|content_model_end_sampling|>")
    assert noted.turn_end == "<|end_message|>"
    with patch.object(CT, "_active", noted):
        assert CT.stop_markers() == []
    _tpl(QWEN3)
    assert CT.stop_markers() == ["<|im_end|>"]


def test_reasoning_markers_made_of_control_tokens_are_kept_in_the_reply():
    """llama-cpp-python reads a reply without its control tokens: the reasoning and answer came
    back as one run of words. A model whose markers are control tokens is read with them in."""
    marks = ("<|message_model|>", "<|content_thinking|>", "<|end_message|>", "<|content_text|>")

    class _Llm:
        metadata = {"tokenizer.chat_template": EFFORT_NOTE}

        def token_bos(self):
            return 0

        def token_eos(self):
            return 0

        def tokenize(self, b, add_bos=False, special=False):
            return list(b.decode())

        def detokenize(self, tokens, prev_tokens=None, special=False):
            text = "".join(tokens)
            if not special:
                for m in marks:
                    text = text.replace(m, "")
            return text.encode()

    llm = _Llm()
    assert CT.for_model(llm).hidden_markers
    with patch.object(GI, "_llm", llm, create=True), \
            patch.object(GI, "_gguf_model_metadata", return_value=_Llm.metadata):
        GI._model_template()
    reply = "<|message_model|><|content_thinking|>plan<|end_message|><|message_model|><|content_text|>Hello."
    assert llm.detokenize(list(reply)).decode() == reply
    assert GI._strip_think_text(reply) == "Hello."

