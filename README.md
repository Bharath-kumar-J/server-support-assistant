# Server support assistant

Ask what's wrong with a server and get the problem, the repair steps and the HPE guide they come from. It can also draft a support ticket, which is created only after you confirm it.

This is a personal demo, not an HPE product. The servers are made up, and tickets are saved only on this computer.

## Run it

You need Windows, Python 3.14 and about 5 GB of free disk space. In this folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn assistant.api:app --port 8001
```

Then open http://localhost:8001. It takes a few seconds to start because it loads the language model.

The two AI models must be in the `models` folder. They are free to download from Hugging Face:

- `models/qwen2.5-1.5b-instruct` from `Qwen/Qwen2.5-1.5B-Instruct`
- `models/bge-small-en-v1.5` from `BAAI/bge-small-en-v1.5`

## How it works

1. **Choose a tool.** If the message is clearly about a server or a ticket, code chooses the tool. Otherwise the language model chooses.
2. **Check the server.** Plain rules read the server's health data and decide what is wrong and how serious it is.
3. **Find the right note.** The question and the notes are turned into numbers that represent their meaning, and the closest note wins. If the match isn't clear, the model decides whether the note really answers the question. If nothing fits, the assistant says so.
4. **Answer.** Code writes the server facts, severity and steps. The model writes only a short introduction to general questions, and code replaces it if it contains new numbers or too many words that aren't in the note.
5. **Confirm.** The model can only draft a ticket. Creating it is a separate request that the model has no way to make.

| File | What it does |
|---|---|
| `assistant/health.py` | Rules that find problems |
| `assistant/guides.py` | Search |
| `assistant/agent.py` | Chooses tools and builds answers |
| `assistant/llm.py` | Runs the language model on this computer |
| `assistant/tickets.py` | Drafts and creates tickets |
| `assistant/api.py`, `assistant/page.html` | Web service and chat page |
| `assistant/demo_servers.py` | Creates the made-up servers |
| `data/guides.json` | The guide notes |

### Why it's built this way

- **Why search notes instead of just asking the model?** A small model makes things up. The notes keep answers tied to a source you can check.
- **Why does code check server health?** A wrong severity or bay number could make someone pull the wrong drive. Rules give the same answer every time and can be tested.
- **Why no vector database?** There are only 130 vectors, so comparing against all of them is instant. A database would make sense with thousands.
- **Why notes in our own words?** HPE's website terms don't allow copying its guides, so the notes are short summaries that link to the official documents.

## Scores

The questions were written before each final run, and the assistant hadn't been tuned on them.

| Test | Score |
|---|---|
| Whole conversations answered correctly | 16 of 20 |
| Right note found first | 16 of 18 |
| Right note in the top 3 | 17 of 18 |
| Correctly answered or declined | 20 of 26 |
| Answered something it should have declined | 0 of 8 |

- An earlier version scored 15 of 20 on a different set of conversations. Those questions then became practice questions.
- After the final run, two of the four wrong conversations were fixed. That version gets 18 of 20 on the same questions, but they are no longer unseen, so 16 of 20 is the fair score.
- Search by meaning put the right note first more often than keyword search (11 of 18) and a mix of both (15 of 18).
- Claude wrote both the notes and the questions, so real users will probably get lower scores. A support engineer hasn't checked the notes.

Run the tests and scores yourself:

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe eval\run_eval.py search
.\.venv\Scripts\python.exe eval\run_eval.py decline
.\.venv\Scripts\python.exe eval\run_eval.py chat
```

## Limits

- **It declines too often.** All 6 mistakes in the answer-or-decline test were questions its notes do cover, such as "Air coming out of the rack is burning hot". It lists the closest topics when this happens.
- **It misses details inside a note.** "What size should the replacement disk be?" is answered in a note, but the assistant declines it.
- **It doesn't remember the conversation.** Each message is handled on its own.
- **The notes are short and cover 29 topics.** They come from the Gen11 troubleshooting guide and two DL560 Gen10 guides. Always check the guide for your own server before a repair.
- **The minimum firmware version is made up**, and so is the limit for a worn SSD (10% life left).
- **There is no sign-in.** Run it only on your own computer.

To use it with real servers, it would need approval from the server owner, a secure way to read iLO data, sign-in, and a review of the notes by a support engineer.
