"""LongMemEval-S (xiaowu0162/LongMemEval, MIT; the 2025-09 cleaned release) on the same memory-system adapters.

Each question comes with its own chat history (about 48 sessions, about 115k tokens), so every question is
its own memory store: ingest its sessions, wait for background processing, retrieve k memories for the
question, answer with the shared answer prompt dated to the question, grade with LongMemEval's official
judge prompts (one per question type; abstention questions are graded on declining to answer).
"""
