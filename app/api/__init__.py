"""HTTP surface (planned; not implemented in G1.1).

Intended responsibility: a minimal HTTP layer (e.g. health checks and, if
chosen, a Telegram webhook endpoint). FastAPI/Uvicorn are deferred until a
gate requires them. Must contain no receipt-analysis business logic.
"""
