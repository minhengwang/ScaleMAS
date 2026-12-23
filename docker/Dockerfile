ARG BASE
FROM ${BASE}
USER root
RUN command -v python3 && command -v git && command -v timeout && command -v bash \
    && mkdir -p /reference /work /submission /opt/scalemas \
    && mv /workspace/executable /reference/executable \
    && chown root:root /reference/executable && chmod 0111 /reference/executable \
    && cp -a /workspace/. /work/ && rm -rf /workspace /work/.git \
    && (getent passwd 10001 >/dev/null || useradd -m -u 10001 -s /bin/bash scalemas) \
    && chown -R 10001:10001 /work /submission \
    && mkdir -p /home/scalemas && chown 10001:10001 /home/scalemas
COPY pack_ws.py /opt/scalemas/pack_ws.py
ENV HOME=/home/scalemas
USER 10001:10001
WORKDIR /work
RUN git init -q && git config user.name ScaleMAS && git config user.email scalemas@local \
    && printf '\nexecutable\n' >> .gitignore && git add -A && git commit -qm 'initial documentation'
ENTRYPOINT ["sleep"]
CMD ["infinity"]
