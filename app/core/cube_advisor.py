"""판독 상태별로 한 번만 Plan을 요청한다. 조립 시계에서는 추론을 기다리지 않는다."""

import json
import threading
import time
from concurrent.futures import Future

from app.core.planner import SCHEMA, schema_ok


def generate(messages, schema):
    from app.ui import ai
    from app.vision import backend

    path = ai.model_path("llm")
    if path is None:
        raise FileNotFoundError("AI 계획 모델 없음")
    return backend.llm_generate_json(path, ai.default_device("llm"), messages, schema)


def recommend(state, model):
    messages = [
        {
            "role": "system",
            "content": (
                "Choose one available Soma piece using cells and sequence. Prefer higher ways. "
                "Replace ID with its exact candidate object_id. Output this compact JSON only: "
                '{"decision":"execute","goal":"give","task_id":null,"steps":['
                '{"skill":"hand_over","object_id":"ID","slot_id":null}],'
                '"question":null,"reason":null}'
            ),
        },
        {"role": "user", "content": state},
    ]
    plan = json.loads(model(messages, SCHEMA))
    if not schema_ok(plan) or plan["decision"] != "execute" or len(plan["steps"]) != 1:
        return None
    step = plan["steps"][0]
    if step["skill"] == "hand_over" and step["slot_id"] is None:
        return step["object_id"]
    return None


class CubeAdvisor:
    def __init__(self, model=generate, timeout=8.0):
        self.model = model
        self.timeout = timeout
        self.future = None
        self.reset()

    def reset(self):
        self.state = None
        self.choice = None
        self.pending = False

    def choose(self, seen, sequence, options):
        """(기다리는 중, 선택한 조각). 늦거나 다른 상태의 답은 버린다."""
        state = json.dumps(
            {
                "cells": {p: sorted(c) for p, c in seen.items()},
                "sequence": sequence,
                "candidates": options,
            },
            sort_keys=True,
        )
        if state != self.state:
            self.reset()
            self.state = state
            if self.future is not None and not self.future.done():
                return False, None
            self.deadline = time.monotonic() + self.timeout
            self.pending = True
            future = self.future = Future()

            def run():
                try:
                    oid = recommend(state, self.model)
                    future.set_result((oid, time.monotonic()))
                except Exception:
                    future.set_result((None, time.monotonic()))

            threading.Thread(target=run, daemon=True, name="cube-plan").start()
        if self.pending:
            if self.future.done():
                self.pending = False
                oid, completed = self.future.result()
                if completed < self.deadline:
                    self.choice = next(
                        (p for p, o in options.items() if o["object_id"] == oid), None
                    )
            elif time.monotonic() >= self.deadline:
                self.pending = False
            else:
                return True, None
        return False, self.choice
