"""The answer prompt (shared by every system) and LongMemEval's official judge prompts.

The judge prompts are copied verbatim from xiaowu0162/LongMemEval src/evaluation/evaluate_qa.py
(`get_anscheck_prompt`, main branch, read 2026-10-04): one per question type, and one for abstention
questions (question IDs ending in _abs), each asking for "yes" or "no".
"""

ANSWER = """You are an assistant with a long-term memory of your past chats with the user. Today is {question_date}. Below are memories retrieved from those chats; draw on them for anything about the user or your past conversations. A memory may be marked with when it was said ("said") and, where known, when the event it describes happened ("event").

Rules:
- Base facts about the user and your past chats only on the memories; if they conflict, prefer the one said most recently.
- Resolve relative dates against the date the memory was said; when asked how long ago or how long between events, count from the dates given and from today.
- If the question depends on something about the user or your past chats that the memories do not contain, say that you don't know rather than guessing.
- When the user asks for advice or recommendations, tailor your answer to what the memories say about them.
- Answer concisely.

Memories:
{memories}

Question: {question}
Answer:"""

_BASE = ("I will give you a question, a correct answer, and a response from a model. Please answer yes if the response "
         "contains the correct answer. Otherwise, answer no. If the response is equivalent to the correct answer or contains "
         "all the intermediate steps to get the correct answer, you should also answer yes. If the response only contains a "
         "subset of the information required by the answer, answer no. ")

JUDGE = {
    "single-session-user": _BASE + "\n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only.",
    "temporal-reasoning": _BASE + "In addition, do not penalize off-by-one errors for the number of days. If the question asks for the number of days/weeks/months, etc., and the model makes off-by-one errors (e.g., predicting 19 days when the answer is 18), the model's response is still correct. \n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only.",
    "knowledge-update": "I will give you a question, a correct answer, and a response from a model. Please answer yes if the response contains the correct answer. Otherwise, answer no. If the response contains some previous information along with an updated answer, the response should be considered as correct as long as the updated answer is the required answer.\n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only.",
    "single-session-preference": "I will give you a question, a rubric for desired personalized response, and a response from a model. Please answer yes if the response satisfies the desired response. Otherwise, answer no. The model does not need to reflect all the points in the rubric. The response is correct as long as it recalls and utilizes the user's personal information correctly.\n\nQuestion: {}\n\nRubric: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only.",
    "abstention": "I will give you an unanswerable question, an explanation, and a response from a model. Please answer yes if the model correctly identifies the question as unanswerable. The model could say that the information is incomplete, or some other information is given but the asked information is not.\n\nQuestion: {}\n\nExplanation: {}\n\nModel Response: {}\n\nDoes the model correctly identify the question as unanswerable? Answer yes or no only.",
}
JUDGE["single-session-assistant"] = JUDGE["single-session-user"]
JUDGE["multi-session"] = JUDGE["single-session-user"]


def judge_prompt(question_type: str, abstention: bool, question: str, answer: str, response: str) -> str:
    return JUDGE["abstention" if abstention else question_type].format(question, answer, response)
