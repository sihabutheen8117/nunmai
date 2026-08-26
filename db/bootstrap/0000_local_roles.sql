-- Local-development roles only. Production identities come from platform automation.
CREATE ROLE nunmai_app LOGIN PASSWORD 'nunmai';
GRANT CREATE ON SCHEMA public TO nunmai_app;

CREATE ROLE nunmai_dagster LOGIN PASSWORD 'dagster';
CREATE DATABASE nunmai_dagster OWNER nunmai_dagster;

CREATE ROLE nunmai_mlflow LOGIN PASSWORD 'mlflow';
CREATE DATABASE nunmai_mlflow OWNER nunmai_mlflow;
