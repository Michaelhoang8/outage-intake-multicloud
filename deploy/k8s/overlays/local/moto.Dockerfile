# Local test dependency only: an AWS API emulator for the kind end-to-end test.
FROM python:3.12-slim
RUN pip install --no-cache-dir "moto[server]==5.1.*" "boto3>=1.34" \
 && groupadd --system --gid 10001 moto && useradd --system --uid 10001 --gid moto --no-create-home moto
USER 10001:10001
EXPOSE 5000
ENTRYPOINT ["moto_server", "-H", "0.0.0.0", "-p", "5000"]
