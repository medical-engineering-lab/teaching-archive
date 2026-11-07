# Use only when requirements.txt matches the selected deployed base image.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
USER root
COPY --chown=tams:tams . /app
USER tams
