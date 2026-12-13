# In-cluster Git server for the GitOps demo. Argo CD pulls from it over HTTP like it would from GitHub.
FROM python:3.12-alpine
RUN apk add --no-cache git && pip install --no-cache-dir dulwich==1.2.22 \
 && adduser -D -u 10003 git
COPY serve.py /app/serve.py
USER 10003
WORKDIR /home/git
HEALTHCHECK NONE
CMD ["python", "/app/serve.py"]
