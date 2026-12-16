# Local development entry points.
#   make backend    FastAPI backend + static frontend on http://localhost:8000 (auto-reload)
#   make frontend   Next.js frontend on http://localhost:3000 (installs its packages on first run)
#   make dev        Run both backend + frontend, stop both by CTRL + C

NEXTJS_DIR := frontend/nextjs

.PHONY: help backend frontend dev

help:
	@sed -n '2,4p' Makefile | sed 's/^# *//'

backend:
	uv run uvicorn main:app --reload

frontend: $(NEXTJS_DIR)/node_modules
	npm --prefix $(NEXTJS_DIR) run dev

$(NEXTJS_DIR)/node_modules: $(NEXTJS_DIR)/package.json
	npm --prefix $(NEXTJS_DIR) install --legacy-peer-deps
	@touch $@

dev:
	$(MAKE) -j2 backend frontend
