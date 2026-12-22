# TrackIt: DevOps issue tracker

TrackIt is a small Jira-style issue board built for DevOps practice, not a Jira clone. It has a browser UI, REST API, and PostgreSQL database, plus Docker, Kubernetes, a Jenkins CI/CD pipeline, Trivy image scanning, Prometheus, Grafana, and Node Exporter.

## Architecture

```text
Browser :8080 / :30080
      |
      v
Frontend: Nginx + HTML/CSS/JavaScript
      | /api and /health
      v
Backend: Flask REST API (:5000) ---- /metrics ----> Prometheus
      |                                             |         |
      v                                             v         v
PostgreSQL (persistent PVC)                    Grafana    Node Exporter

Jenkins: test -> build -> scan -> push to Docker Hub -> deploy to Kubernetes
```

The UI supports issue creation, editing, deletion, search, and status filtering. Issues have a summary, description, status, priority, assignee, and timestamps. The API validates input, exposes health probes and Prometheus metrics, and uses parameterized SQL.

## Important: AWS Free Tier sizing

AWS free-tier eligibility, instance types, and charges vary by account, region, and current AWS terms. Check the EC2 pricing page and your billing dashboard before creating resources. A 1 GiB `t2.micro`/`t3.micro` is **not enough to reliably run Jenkins, Kubernetes, PostgreSQL, Prometheus, Grafana, and the app together**. Jenkins builds and monitoring can exhaust its memory.

For a low-cost practice setup:

1. Keep Jenkins and its build tools on an existing Linux computer/VM.
2. Use one Ubuntu EC2 instance for K3s and the app.
3. Start with the app and PostgreSQL; apply monitoring only when memory allows. Prometheus/Grafana are included but optional at runtime.
4. If you need every component continuously on AWS, use a larger instance (at least 4 GiB RAM is more comfortable) and expect charges. Do not assume it is free tier.

Kubernetes resource requests are intentionally small. They are starting points, not a guarantee that every pod will fit on a micro instance. PostgreSQL's K3s local-path volume survives pod restarts but **not instance/disk loss**; back up data you care about.

## 1. Run locally with Docker Compose

Prerequisites: Git, Docker Desktop (or Docker Engine) and the Docker Compose plugin.

```bash
git clone YOUR_REPOSITORY_URL
cd Devops_Jenkins_Practice_project
docker compose up --build -d
docker compose ps
```

Open [http://localhost:8080](http://localhost:8080), create a few issues, and try editing/filtering them. Compose starts PostgreSQL, the API, and the frontend. PostgreSQL data is kept in the `postgres-data` Docker volume.

Useful local checks:

```bash
curl http://localhost:8080/health/ready
curl http://localhost:8080/api/issues
curl http://localhost:8080/metrics
```

To run backend tests locally, install Python 3.12 and run:

```bash
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell instead:
# .venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements-dev.txt
python -m pytest -q backend/test_app.py
```

Stop the local stack with `docker compose down`. Add `-v` only if you intentionally want to delete the local PostgreSQL data.

## 2. Create and prepare the Ubuntu EC2 host

Create an Ubuntu LTS EC2 instance using an instance type/account offer whose pricing you have checked. Attach enough EBS disk for the OS, containers, and the 5 GiB database claim (for example, at least 12 GiB total). Use an SSH key and restrict inbound rules to your IP:

| Port | Purpose | Security group source |
|---|---|---|
| 22 | SSH administration | Your IP `/32` |
| 30080 | TrackIt web UI | Your IP `/32` |
| 6443 | Kubernetes API for remote Jenkins | Jenkins egress IP `/32`; omit if Jenkins runs on the EC2 host |
| 30300 | Grafana, only when monitoring is enabled | Your IP `/32` |
| 30090 | Prometheus, optional troubleshooting | Your IP `/32` |

Do **not** expose PostgreSQL port 5432, Node Exporter port 9100, or Jenkins port 8080 to the public internet. Restrict SSH and all practice interfaces; NodePort endpoints have no built-in authentication or TLS.

Connect, install K3s, and set up kubectl:

```bash
ssh -i YOUR_KEY.pem ubuntu@YOUR_EC2_PUBLIC_IP
sudo apt-get update
sudo apt-get install -y curl
PUBLIC_DNS="ec2-REPLACE-WITH-YOUR-PUBLIC-DNS.compute-1.amazonaws.com"
curl -sfL https://get.k3s.io | INSTALL_K3S_EXEC="server --write-kubeconfig-mode 600 --disable traefik --tls-san $PUBLIC_DNS" sh -
mkdir -p "$HOME/.kube"
sudo cp /etc/rancher/k3s/k3s.yaml "$HOME/.kube/config"
sudo chown "$(id -u):$(id -g)" "$HOME/.kube/config"
kubectl get nodes
```

The K3s local-path provisioner provides the PostgreSQL PVC on the instance disk. Traefik is disabled because this project exposes a NodePort instead.

Clone the project onto the host (or copy the `k8s/` directory there), then create the namespace and secrets. Use unique passwords; do not put real passwords in YAML, shell history, Git, or screenshots. These commands prompt without echoing the database password:

```bash
kubectl apply -f k8s/namespace.yaml
read -s -p "Set a PostgreSQL password: " DB_PASSWORD; echo
kubectl -n trackit create secret generic ticket-db \
  --from-literal=POSTGRES_DB=tickets \
  --from-literal=POSTGRES_USER=tickets \
  --from-literal=POSTGRES_PASSWORD="$DB_PASSWORD"
unset DB_PASSWORD
```

Change the two `your-dockerhub-username` image values in `Jenkinsfile` to your Docker Hub namespace. For manual image deployment, also update the two image values in `k8s/app.yaml`. Create two **public** Docker Hub repositories named `trackit-api` and `trackit-frontend`. Public images avoid needing an image-pull secret on the cluster.

## 3. Bootstrap the Kubernetes app

The first image needs to exist in Docker Hub. You can either run the Jenkins pipeline in step 5 or build/push both images manually from a machine with Docker:

```bash
docker login
docker build -t YOUR_DOCKERHUB_USER/trackit-api:latest backend
docker build -t YOUR_DOCKERHUB_USER/trackit-frontend:latest frontend
docker push YOUR_DOCKERHUB_USER/trackit-api:latest
docker push YOUR_DOCKERHUB_USER/trackit-frontend:latest
```

On the EC2 host, apply the workloads and wait for readiness:

```bash
kubectl apply -f k8s/postgres.yaml
kubectl apply -f k8s/app.yaml
kubectl -n trackit get pods -w
```

Open `http://<EC2-PUBLIC-IP>:30080`. Check deployment status and logs if a pod does not become ready:

```bash
kubectl -n trackit get pods,services,pvc
kubectl -n trackit describe pod POD_NAME
kubectl -n trackit logs deployment/ticket-api
```

## 4. Set up Jenkins CI/CD

Run Jenkins on a separate Linux host/VM with Docker Engine, Docker CLI, Python 3, Node.js, kubectl, Trivy, Git, and the Jenkins Pipeline, Git, and Credentials plugins. The Jenkins agent executing this pipeline needs those same CLI tools and permission to use Docker. Access to the Docker socket is effectively root access on that agent; use a trusted, isolated practice machine.

Configure Jenkins as a **Multibranch Pipeline** pointing at this Git repository and allow it to discover the `main` branch. Pipeline stages run tests, syntax-check JavaScript, build both images, and scan images on every branch. Only `main` pushes images and deploys. Configure these Jenkins credentials:

| Credential ID | Jenkins type | Contents |
|---|---|---|
| `dockerhub-creds` | Username with password | Docker Hub username and an access token (not your account password) |
| `trackit-kubeconfig` | Secret file | Kubeconfig for the restricted deployment account described below |

### Restricted deployment identity

On the EC2 host, create the namespace-scoped deployer Role and ServiceAccount:

```bash
kubectl apply -f k8s/jenkins-rbac.yaml
PUBLIC_DNS="ec2-REPLACE-WITH-YOUR-PUBLIC-DNS.compute-1.amazonaws.com"
TOKEN="$(kubectl -n trackit create token trackit-deployer --duration=24h)"
KUBECONFIG_FILE="$HOME/trackit-deployer.kubeconfig"
kubectl config set-cluster trackit \
  --server="https://$PUBLIC_DNS:6443" \
  --certificate-authority=/var/lib/rancher/k3s/server/tls/server-ca.crt \
  --embed-certs=true --kubeconfig="$KUBECONFIG_FILE"
kubectl config set-credentials trackit-deployer \
  --token="$TOKEN" --kubeconfig="$KUBECONFIG_FILE"
kubectl config set-context trackit \
  --cluster=trackit --user=trackit-deployer --namespace=trackit \
  --kubeconfig="$KUBECONFIG_FILE"
kubectl config use-context trackit --kubeconfig="$KUBECONFIG_FILE"
chmod 600 "$KUBECONFIG_FILE"
unset TOKEN
```

Replace `PUBLIC_DNS` with the same DNS name used for the K3s `--tls-san`, then copy this kubeconfig securely to the Jenkins credentials UI as the `trackit-kubeconfig` **secret file** credential. For example, copy it with `scp -i YOUR_KEY.pem ubuntu@YOUR_EC2_PUBLIC_IP:/home/ubuntu/trackit-deployer.kubeconfig .`, upload it in Jenkins, and remove the local copy. The token expires after 24 hours; generate a replacement and update the Jenkins credential when it expires. Never commit the kubeconfig or grant the pipeline a cluster-admin kubeconfig.

If Jenkins runs on the same EC2 host, use the local K3s API address and do not open port 6443 publicly. The Jenkins deployment role is limited to app/database Services, Pods, Deployments, and StatefulSets in the `trackit` namespace; namespace creation and secrets are an administrator task.

Install Trivy on the agent following Aqua Security's official installation instructions. The scan stage blocks a build on `CRITICAL` or `HIGH` findings. Review the report and update vulnerable base images/dependencies rather than disabling the gate.

Push the project to `main` and run the Multibranch Pipeline. For each main-branch build, Jenkins pushes immutable build-number tags plus `latest`, applies the Kubernetes manifests, updates deployments to the build-number tags, and waits for both rollouts. If a scan fails, the push and deployment stages do not run.

## 5. Enable monitoring (optional on small instances)

Create the Grafana admin password as a Kubernetes Secret. The password is not stored in the repository:

```bash
read -s -p "Set a Grafana admin password: " GRAFANA_PASSWORD; echo
kubectl -n trackit create secret generic monitoring-auth \
  --from-literal=GF_SECURITY_ADMIN_PASSWORD="$GRAFANA_PASSWORD"
unset GRAFANA_PASSWORD
kubectl apply -f k8s/monitoring.yaml
kubectl -n trackit get pods -w
```

Open Grafana at `http://<EC2-PUBLIC-IP>:30300` (username `admin`, password is the secret you just set). Prometheus is available at `http://<EC2-PUBLIC-IP>:30090`. Grafana is provisioned with Prometheus as its default data source. Useful PromQL expressions:

```promql
up
rate(ticket_api_requests_total[5m])
histogram_quantile(0.95, sum by (le) (rate(ticket_api_request_duration_seconds_bucket[5m])))
node_memory_MemAvailable_bytes
rate(node_cpu_seconds_total{mode!="idle"}[5m])
```

Node Exporter reports host metrics; the API exposes request counts and latency. Prometheus stores only three days of data in an ephemeral volume and Grafana dashboards/settings are not persisted. Monitoring data will be lost when those pods are recreated.

## 6. Operate and troubleshoot

```bash
kubectl -n trackit get all
kubectl -n trackit rollout status deployment/ticket-api
kubectl -n trackit logs deployment/ticket-api
kubectl -n trackit logs statefulset/postgres
kubectl -n trackit describe pvc
```

The app's liveness/readiness probes let Kubernetes restart unhealthy containers and wait for PostgreSQL before routing traffic. `kubectl rollout status` in Jenkins makes deployment failure visible in the build. API requests are available under `/api/issues`; readiness and liveness are `/health/ready` and `/health/live`; metrics are `/metrics`.

## 7. Clean up

Delete the Kubernetes practice resources:

```bash
kubectl delete namespace trackit
```

This also deletes the namespace's database PVC and its data. Terminate the EC2 instance and remove any EBS volumes, snapshots, elastic IPs, or other AWS resources you created; verify the AWS billing console. On your local machine, run `docker compose down` (and optionally `docker compose down -v` to delete local DB data).

## Repository map

```text
backend/             Flask API, PostgreSQL access, metrics, and tests
frontend/            Jira-inspired responsive issue board and Nginx proxy
k8s/                 K3s app, database, monitoring, and Jenkins RBAC manifests
docker-compose.yml   Local three-tier development environment
Jenkinsfile          Main-branch Docker Hub CI/CD pipeline with Trivy scanning
```
