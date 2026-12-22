PROJECT ?= fixtures/city-library

run:            ## start the workbench on http://127.0.0.1:8765 (Python only; uses committed web/dist)
	uv run python -m rdf_workbench $(PROJECT)

start:          ## start without a project: open or create one in the browser
	uv run python -m rdf_workbench

test:           ## run the automated acceptance tests
	uv run pytest -q

web:            ## rebuild the SPA into web/dist (needs Node, build time only)
	cd web && npm ci && npx vite build

dev:            ## SPA dev server with hot reload on :5173 (start `make run` too)
	cd web && npx vite

.PHONY: run start test web dev
