"""Runs the chat model locally on the CPU."""
import os
import threading

from . import config


class LocalLLM:
    def __init__(self):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, DynamicCache

        torch.set_num_threads(max(1, (os.cpu_count() or 4) - 2))
        self._torch = torch
        self._new_cache = DynamicCache
        self._tokenizer = AutoTokenizer.from_pretrained(config.CHAT_MODEL, local_files_only=True)
        self._model = AutoModelForCausalLM.from_pretrained(
            config.CHAT_MODEL, dtype=torch.bfloat16, local_files_only=True
        ).eval()
        # Always pick the most likely word, so the same question gives the same answer.
        settings = self._model.generation_config
        settings.do_sample, settings.temperature, settings.top_p, settings.top_k = False, None, None, None
        self._lock = threading.Lock()
        self._caches = {}  # one for each kind of prompt: (cache, token IDs)

    def _reusable_cache(self, kind: tuple, ids: list[int]):
        """Keep the part of the last prompt of this kind that this one repeats, so it isn't read again."""
        cache, cached_ids = self._caches.pop(kind, (None, []))  # stays removed if generation fails part way
        shared = 0
        for old, new in zip(cached_ids, ids[:-1]):  # the last token must always be processed
            if old != new:
                break
            shared += 1
        if cache is None or shared == 0:
            return self._new_cache(config=self._model.config)
        extra = cache.get_seq_length() - shared
        if extra:
            cache.crop(-extra)  # a negative number removes that many tokens from the end
        return cache

    def chat(self, messages: list[dict], tools: list[dict] | None = None, max_new_tokens: int = 80, start: str = "") -> str:
        """Return the model's reply. If start is given, the reply must begin with it."""
        inputs = self._tokenizer.apply_chat_template(
            messages, tools=tools, add_generation_prompt=True, return_tensors="pt", return_dict=True
        )
        if start:
            extra = self._tokenizer(start, add_special_tokens=False, return_tensors="pt")
            inputs = {k: self._torch.cat([inputs[k], extra[k]], dim=1) for k in ("input_ids", "attention_mask")}
        ids = inputs["input_ids"][0].tolist()
        with self._lock, self._torch.inference_mode():
            kind = (messages[0]["content"], len(tools or []))
            cache = self._reusable_cache(kind, ids)
            output = self._model.generate(**inputs, cache=cache, max_new_tokens=max_new_tokens)[0].tolist()
            self._caches[kind] = (cache, output[: cache.get_seq_length()])
        return start + self._tokenizer.decode(output[len(ids):], skip_special_tokens=True).strip()
