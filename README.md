# Server support assistant

Ask what's wrong with a server and get the problem, the repair steps and a link to the HPE guide. It can also draft a support ticket, which is created only after you confirm it.

This is a personal demo, not an HPE product. All the servers are made up.

## Open the website

**http://localhost:8001**

The website runs on your own computer, so this link works only after you start it with the steps below.

## Start it

You need Windows, Python 3.14 and about 5 GB of free disk space.

1. Download the two free AI models into these folders:
   - [Qwen2.5-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct) into `models/qwen2.5-1.5b-instruct`
   - [bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) into `models/bge-small-en-v1.5`

2. Install it (first time only). Run this in the project folder:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Start it, then open http://localhost:8001:

   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn assistant.api:app --port 8001
   ```

## How it works

1. **Check the server.** Fixed rules find the problem, so the AI doesn't guess it.
2. **Find the guide.** Search picks the guide note closest in meaning to your question.
3. **Answer.** Code writes the facts and repair steps. The AI only adds a short introduction to general questions.

## Results and limits

- It got 16 of 20 test conversations right, on questions it wasn't tuned on.
- It covers 29 topics, and sometimes says it doesn't know when it should.
- It doesn't remember earlier messages.
- Always check the official guide before a repair.
