# Docker: Quickstart

> **Step 1** - Install & Open Docker Desktop

Follow instructions at https://www.docker.com/products/docker-desktop/


> **Step 2** - [Follow this flow](https://www.youtube.com/watch?v=x1gKFt_6Us4)

This mainly includes cloning the '.env.example' file, adding your API Keys to the cloned file and saving the file as '.env'

In `requirements.txt` add the relevant langchain packages for the LLM your choose (langchain-google-genai, langchain-deepseek, langchain_mistralai for example)

> **Step 3** - Within root, run with Docker.

```bash
docker-compose up --build
```

If that doesn't work, try running it without the dash:
```bash
docker compose up --build
```

`.env` and `.env.local` files are never copied into the images. Compose loads the root `.env` into the backend containers at runtime, so every setting in it (`RETRIEVER`, `SMART_LLM`, provider keys, ...) still applies, and the stack also starts without one. Loading an optional `env_file` requires Docker Compose 2.24 or newer.

`outputs/`, `my-docs/`, `logs/` and `data/` (saved reports and chats) are not copied either. Compose mounts the first three into the backend container; with `docker run`, mount the ones you need.

> **Step 4** - By default, if you haven't uncommented anything in your docker-compose file, this flow will start 2 processes:
 - the Python server running on localhost:8000
 - the React app running on localhost:3000

Visit localhost:3000 on any browser and enjoy researching!


## Running with the Docker CLI

If you want to run the Docker container without using docker-compose, you can use the following command:

```bash
docker run -it --name gpt-researcher -p 8000:8000 --env-file .env  -v /absolute/path/to/gptr_docs:/usr/src/app/my-docs  gpt-researcher
```

This will run the Docker container and mount the `/gptr_docs` directory to the container's `/usr/src/app/my-docs` directory for analysis by the GPTR API Server.

If you build `Dockerfile.fullstack` or `frontend/nextjs/Dockerfile` yourself, put `NEXT_PUBLIC_*` values in `frontend/nextjs/.env.production`. `next build` compiles them into the browser code, so this file is copied into the build. Never put a secret in it.

## Prebuilt images

Every release publishes multi-arch (`linux/amd64`, `linux/arm64`) images to the GitHub Container Registry, tagged with the release version and `latest`. Builds of `main` are tagged `dev`.

```bash
docker pull ghcr.io/assafelovic/gpt-researcher:latest
docker pull ghcr.io/assafelovic/gpt-researcher-frontend-nextjs:latest
```
