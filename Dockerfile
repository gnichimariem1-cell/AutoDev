FROM python:3.11-slim

# nodejs/npm : requis pour installer le CLI Claude Code (agent Developer)
# libatomic1 : requis par le Node.js fourni avec Playwright (playwright install)
RUN apt-get update && apt-get install -y --no-install-recommends \
    nodejs \
    npm \
    libatomic1 \
    git \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g @anthropic-ai/claude-code
# Client Docker + Compose : permet au Docker Validation Agent de tester la
# configuration generee (necessite le socket Docker, voir docker-compose.validation.yml)
COPY --from=docker:27-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker:27-cli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Navigateur Chromium pour les scenarios d'interface de l'Agent E2E (environ 400 Mo)
RUN python -m playwright install --with-deps chromium

COPY . .

ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    GRADIO_SERVER_NAME=0.0.0.0 \
    GRADIO_SERVER_PORT=7860

EXPOSE 7860

CMD ["python", "-m", "src.agent_form.app"]
