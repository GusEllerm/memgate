"""BEAM (Tavakoli et al., "Beyond a Million Tokens", ICLR 2026; arXiv 2510.27246), 100K tier, on the same adapters.

20 conversations (3 or 5 sessions each, 5,732 turns), 400 probing questions: two per conversation for each of ten
memory abilities, scored per rubric item by an LLM judge with partial credit (event ordering by Kendall tau-b).
Data is CC BY-SA 4.0 and the authors' code MIT: `scripts/get_beam.sh` fetches both into data/beam/ (gitignored), and
the judge prompts are read unmodified from the authors' checkout (`smbench.beam.prompts`).
"""
