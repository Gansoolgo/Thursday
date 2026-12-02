"""로컬 Phi 체크포인트에 소마큐브 대화 LoRA 어댑터를 학습한다."""

import argparse
import json
from pathlib import Path


def read_rows(path):
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def tokenize(rows, tokenizer, max_length):
    result = []
    for row in rows:
        messages = row["messages"]
        prompt = tokenizer.apply_chat_template(
            messages[:-1], tokenize=True, add_generation_prompt=True, return_dict=False
        )
        full = tokenizer.apply_chat_template(
            messages, tokenize=True, add_generation_prompt=False, return_dict=False
        )
        if full[:len(prompt)] != prompt or len(full) <= len(prompt):
            raise ValueError("Phi 대화 서식에서 마지막 답변의 시작점을 확인할 수 없습니다.")
        if len(full) > max_length:
            raise ValueError(f"대화가 --max-length를 넘었습니다. ({len(full)} > {max_length})")
        result.append({"input_ids": full, "attention_mask": [1] * len(full),
                       "labels": [-100] * len(prompt) + full[len(prompt):]})
    return result


def evaluate_answers(model, tokenizer, rows, torch):
    """같은 입력에서 구조화된 판단·대상·목표 칸의 일치를 센다."""
    model.eval()
    scores = {}
    for row in rows:
        messages = row["messages"]
        inputs = tokenizer.apply_chat_template(
            messages[:-1], tokenize=True, add_generation_prompt=True, return_tensors="pt", return_dict=True
        ).to(model.device)
        with torch.inference_mode():
            output = model.generate(**inputs, max_new_tokens=180, do_sample=False,
                                    pad_token_id=tokenizer.pad_token_id)
        answer = tokenizer.decode(output[0, inputs.input_ids.shape[1]:], skip_special_tokens=True)
        expected = json.loads(messages[-1]["content"])
        try:
            predicted = json.loads(answer)
        except json.JSONDecodeError:
            predicted = None
        fields = ("decision", "object_id", "cells")
        correct = isinstance(predicted, dict) and all(
            field in predicted and predicted[field] == expected[field] for field in fields
        )
        stats = scores.setdefault(row["scenario"], {"correct": 0, "total": 0})
        stats["correct"] += int(correct)
        stats["total"] += 1
    return scores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--steps", type=int, default=100)
    parser.add_argument("--max-length", type=int, default=1024)
    parser.add_argument("--compare-groups", type=int, default=0, help="학습 전후 생성 평가에 쓸 평가 그룹 수")
    args = parser.parse_args()
    if args.steps < 1 or args.max_length < 1 or args.compare_groups < 0:
        parser.error("학습 단계와 길이는 양수이고 평가 그룹 수는 0 이상이어야 합니다.")
    if not (args.model / "config.json").is_file():
        parser.error("원본 Phi Transformers 모델 폴더를 지정하세요.")
    if (args.model / "openvino_model.xml").exists():
        parser.error("OpenVINO 모델 대신 원본 Phi Transformers 체크포인트를 지정하세요.")
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error("학습 결과를 저장할 비어 있는 폴더를 지정하세요.")
    train_rows = read_rows(args.data / "train.jsonl")
    eval_rows = read_rows(args.data / "eval.jsonl")
    train_groups = {row["solution_group"] for row in train_rows}
    eval_groups = {row["solution_group"] for row in eval_rows}
    if not train_groups or not eval_groups or train_groups & eval_groups:
        parser.error("학습·평가용 해답 그룹이 분리되어 있어야 합니다.")

    try:
        import torch
        from peft import LoraConfig, get_peft_model
        from transformers import (
            AutoModelForCausalLM,
            AutoTokenizer,
            DataCollatorForSeq2Seq,
            Trainer,
            TrainingArguments,
        )
    except ImportError as error:
        raise SystemExit(f"별도 학습 환경의 의존성이 필요합니다. {error}") from error

    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        parser.error("이 학습 설정은 BF16을 지원하는 CUDA GPU가 필요합니다.")
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    tokenizer.padding_side = "right"
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    train = tokenize(train_rows, tokenizer, args.max_length)
    evaluation = tokenize(eval_rows, tokenizer, args.max_length)
    model = AutoModelForCausalLM.from_pretrained(args.model, local_files_only=True, torch_dtype=torch.bfloat16)
    model.config.use_cache = False
    model = get_peft_model(model, LoraConfig(
        task_type="CAUSAL_LM", target_modules="all-linear", r=8, lora_alpha=16, lora_dropout=.05
    ))
    trainer = Trainer(
        model=model,
        args=TrainingArguments(
            output_dir=str(args.out), max_steps=args.steps, learning_rate=1e-4,
            per_device_train_batch_size=1, gradient_accumulation_steps=8,
            per_device_eval_batch_size=1, prediction_loss_only=True,
            bf16=True, gradient_checkpointing=True,
            gradient_checkpointing_kwargs={"use_reentrant": False},
            save_strategy="no", logging_steps=10, report_to=[], seed=42,
        ),
        train_dataset=train,
        eval_dataset=evaluation,
        data_collator=DataCollatorForSeq2Seq(tokenizer, label_pad_token_id=-100),
    )
    selected = set(sorted(eval_groups)[:args.compare_groups])
    comparison_rows = [row for row in eval_rows if row["solution_group"] in selected]
    scores = {}
    if comparison_rows:
        with model.disable_adapter():
            scores["before"] = evaluate_answers(model, tokenizer, comparison_rows, torch)
    trainer.train()
    trainer.save_model(str(args.out / "adapter"))
    tokenizer.save_pretrained(args.out / "adapter")
    scores["eval_loss"] = trainer.evaluate()["eval_loss"]
    if comparison_rows:
        scores["after"] = evaluate_answers(model, tokenizer, comparison_rows, torch)
    (args.out / "metrics.json").write_text(json.dumps(scores, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
