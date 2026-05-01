.PHONY: build build-prod serve serve-build serve-prod

# CPU (default)
# Works on any machine, no GPU or NVIDIA Container Toolkit required.

build:
	docker compose build

build-prod:
	docker compose -f docker-compose.yml -f docker-compose.prod.yml build

serve:
	docker compose up

serve-build:
	docker compose up --build

serve-prod:
	docker compose -f docker-compose.yml -f docker-compose.prod.yml up
