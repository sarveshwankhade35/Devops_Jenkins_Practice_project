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

Create an Ubuntu LTS EC2 instance for the Kubernetes application using an instance type/account offer whose pricing you have checked. Attach enough EBS disk for the OS, containers, and the 5 GiB database claim (for example, at least 12 GiB total). Use an SSH key and restrict inbound rules to your IP:

| Port | Purpose | Security group source |
|---|---|---|
| 22 | SSH administration | Your IP `/32` |
| 30080 | TrackIt web UI | Your IP `/32` |
| 6443 | Kubernetes API for remote Jenkins | Jenkins egress IP `/32`; omit if Jenkins runs on the EC2 host |
| 30300 | Grafana, only when monitoring is enabled | Your IP `/32` |
| 30090 | Prometheus, optional troubleshooting | Your IP `/32` |

If Jenkins runs on a separate server, add a separate Ubuntu host and use the Jenkins-specific setup below. Do **not** expose PostgreSQL port 5432, Node Exporter port 9100, or Jenkins port 8080 to the public internet. Restrict SSH and all practice interfaces; NodePort endpoints have no built-in authentication or TLS.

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

The configured Docker Hub namespace is `sarveshwankhade569`, matching the provided `trackit-api` and `trackit-frontend` repositories. If you use another Docker Hub account, change the image namespace in both `Jenkinsfile` and `k8s/app.yaml`. Create both repositories in that namespace. Public images avoid needing an image-pull secret on the cluster.

## 3. Bootstrap the Kubernetes app

The first image needs to exist in Docker Hub. You can either run the Jenkins pipeline in step 4 or build/push both images manually from a machine with Docker:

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

Do not apply every file in `k8s/` at once during initial setup. The app requires the `ticket-db` Secret created above, and the optional monitoring stack requires `monitoring-auth` (created in step 5). Create each Secret before applying the workloads that reference it.

Open `http://<EC2-PUBLIC-IP>:30080`. Check deployment status and logs if a pod does not become ready:

```bash
kubectl -n trackit get pods,services,pvc
kubectl -n trackit describe pod POD_NAME
kubectl -n trackit logs deployment/ticket-api
```

## 4. Install Jenkins and expose its web UI safely

Jenkins can run on a second Ubuntu server or an existing trusted Linux VM. A separate EC2 instance may incur additional charges; check your account pricing first. Keep Jenkins off the 1 GiB app host if it causes memory pressure. Jenkins stores job configuration and credentials under `/var/lib/jenkins`, so use a persistent disk and keep it backed up.

### Install Jenkins LTS on Ubuntu

SSH into the Jenkins Ubuntu host. Install Java 21 (or the Java version required by the Jenkins LTS you install), then follow the **current official Jenkins Debian/Ubuntu repository instructions** to add the Jenkins LTS package repository and signing key. Repository key URLs and supported Java versions can change; use the commands from [Jenkins Linux installation documentation](https://www.jenkins.io/doc/book/installing/linux/), not an unofficial download.

After adding the official repository, install and start Jenkins:

```bash
sudo apt-get update
sudo apt-get install -y fontconfig openjdk-21-jre
java -version
sudo apt-get update
sudo apt-get install -y jenkins
sudo systemctl enable --now jenkins
sudo systemctl status jenkins --no-pager
```

Jenkins listens on TCP port `8080` by default. **Do not open port 8080 to `0.0.0.0/0`.** Choose one of these access patterns:

#### Recommended for a practice server: SSH tunnel (no public Jenkins port)

In the Jenkins EC2 security group, allow inbound SSH port 22 from **your current public IP `/32` only**. Do not add inbound 8080, 80, or 443 rules. From your own computer, keep this command running:

```bash
ssh -i YOUR_JENKINS_KEY.pem -L 18080:127.0.0.1:8080 ubuntu@YOUR_JENKINS_EC2_PUBLIC_IP
```

Open [http://localhost:18080](http://localhost:18080) in your local browser. The browser connection is forwarded through SSH; Jenkins remains inaccessible directly from the public internet. The local port is `18080` to avoid conflict with the local Docker Compose app on port `8080`. If Jenkins is installed on a different Linux distribution/user, replace `ubuntu` with that SSH user. Keep the SSH terminal open while using Jenkins.

Retrieve the one-time setup password on the Jenkins host:

```bash
sudo cat /var/lib/jenkins/secrets/initialAdminPassword
```

Paste it into the setup page, install the suggested plugins, create a named administrator account with a strong unique password, and finish setup. Do not leave Jenkins in the initial setup wizard or use the initial password as your permanent password.

#### Optional: publish Jenkins through HTTPS and a domain

Use this only if you need browser access without an SSH tunnel. Assign a DNS name (for example `jenkins.example.com`) to the Jenkins host's stable public IP, and use an HTTPS reverse proxy. In the Jenkins host security group allow:

| Port | Purpose | Source |
|---|---|---|
| 22 | SSH administration | Your IP `/32` |
| 80 | ACME certificate issuance and HTTP-to-HTTPS redirect | Public internet if using HTTP-01; otherwise use a DNS challenge and keep closed |
| 443 | HTTPS Jenkins UI | Prefer your IP `/32`; broader access only if necessary |

Point `jenkins.example.com` at the Jenkins server's public IP, then install Nginx and Certbot:

```bash
sudo apt-get update
sudo apt-get install -y nginx certbot python3-certbot-nginx
```

Create `/etc/nginx/sites-available/jenkins` with this HTTP reverse-proxy configuration:

```nginx
server {
    listen 80;
    server_name jenkins.example.com;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 300;
        proxy_request_buffering off;
    }
}
```

Enable the site and let Certbot configure HTTPS and certificate renewal:

```bash
sudo ln -s /etc/nginx/sites-available/jenkins /etc/nginx/sites-enabled/jenkins
sudo nginx -t
sudo systemctl reload nginx
sudo certbot --nginx -d jenkins.example.com
```

Follow Certbot's prompts and choose the HTTPS redirect option. Confirm `https://jenkins.example.com` works, then set Jenkins' public root URL to `https://jenkins.example.com/` under **Manage Jenkins → System**. The proxy forwards host/client/protocol headers and WebSocket upgrades, which Jenkins needs for its UI and agents.

Allow inbound 443 only from trusted client IPs whenever possible. Do not expose port 8080 publicly, even when Nginx is installed; only the reverse proxy should be reachable. Use a valid TLS certificate, keep Jenkins and plugins updated, use named non-admin accounts, and grant anonymous users no permissions. Avoid publishing Jenkins at all if the SSH tunnel is sufficient.

### Prepare the Jenkins build agent

The agent running this repository's `Jenkinsfile` needs Git, Docker Engine/CLI, `kubectl`, and Trivy. For a single-server practice setup, install these on the Jenkins host and run builds on the built-in agent. For better isolation, create a separate Linux Jenkins agent and install the tools there. This pipeline uses `sh`, `docker`, `trivy`, and `kubectl`; it runs Python tests and the JavaScript syntax check inside temporary Python and Node containers, so Python and Node.js do not need to be installed on the Jenkins host.

The Jenkins service account must be able to access Docker. On a single-host practice installation, adding `jenkins` to the `docker` group is a common setup:

```bash
sudo usermod -aG docker jenkins
sudo systemctl restart jenkins
id jenkins
sudo -u jenkins docker version
sudo -u jenkins docker info
```

Run these commands on the **machine that actually executes the pipeline**. If you use a separate Jenkins agent, add that agent's service account (often `jenkins`) to the `docker` group and restart the agent service there; restarting the controller does not update a remote agent's group memberships. After the restart, `id jenkins` should list `docker`, and both Docker checks should succeed. If not, inspect `ls -l /var/run/docker.sock` and `sudo systemctl status docker --no-pager`; the socket should be owned by the `docker` group and the daemon should be running. Do not fix this with `chmod 666 /var/run/docker.sock` or by exposing the Docker API on a network port.

Docker group access is effectively root access to the host. Only do this on a trusted, isolated practice server; do not run untrusted pull-request builds on an agent with Docker socket access. Confirm the `jenkins` account can execute `docker`, `trivy`, and `kubectl` after configuring the agent. Follow the Docker vendor's Ubuntu installation instructions and Trivy's official installation instructions for current package setup. The pipeline now has a Docker access preflight stage and skips image cleanup when the agent cannot reach Docker, so the original permission error is reported directly rather than repeated in post-build cleanup.

### Configure the Jenkins pipeline

In **Manage Jenkins → Plugins**, ensure Git, Pipeline, Credentials, and GitHub Branch Source plugins are installed. Configure Jenkins as a **Multibranch Pipeline** pointing at this Git repository, with GitHub branch discovery enabled for `main`. The repository must be pushed to GitHub and include the root `Jenkinsfile`.

For SSH-tunnel-only access, enable periodic branch indexing in the Multibranch Pipeline configuration; GitHub cannot send webhooks to `localhost` or a private server. If Jenkins is reachable through HTTPS, add a webhook in the GitHub repository under **Settings → Webhooks** with payload URL `https://jenkins.example.com/github-webhook/`, content type `application/json`, and push events enabled. After saving, check the webhook's **Recent Deliveries** in GitHub and trigger a branch scan in Jenkins to confirm it works. Keep Jenkins authentication enabled. If restricting public HTTPS access by IP, ensure the GitHub webhook sender IP ranges are allowed too; otherwise use periodic indexing instead.

Pipeline stages run backend tests, syntax-check JavaScript, build both images, and scan them on every branch. Only `main` pushes images and deploys. The Jenkinsfile recognizes `main` in a Multibranch Pipeline and `origin/main` in a regular Pipeline job's Git checkout; other branches intentionally skip push/deploy. Configure these Jenkins credentials under **Manage Jenkins → Credentials**:

| Credential ID | Jenkins type | Contents |
|---|---|---|
| `dockerhub-creds` | Username with password | Docker Hub username and an access token (not your account password) |
| `trackit-kubeconfig` | Secret file | Kubeconfig for the restricted deployment account described below |

Add the Kubernetes credential in Jenkins before running the deploy stage:

1. Go to **Manage Jenkins → Credentials → System → Global credentials (unrestricted) → Add Credentials**. If the pipeline is inside a folder, add it to that folder's credentials store so the job can access it.
2. Set **Kind** to **Secret file**, upload the generated `trackit-deployer.kubeconfig`, and set **ID** exactly to `trackit-kubeconfig`.
3. Save the credential. The ID is case-sensitive and must match the `credentialsId` in the Jenkinsfile.

### Connect Jenkins to Kubernetes using restricted credentials

On the EC2 host running K3s (this may also be the Jenkins host), create the namespace-scoped deployer Role and ServiceAccount. The `trackit` namespace and database secret must already exist as described above; Jenkins intentionally does not create namespaces or secrets:

```bash
set -e
kubectl apply -f k8s/jenkins-rbac.yaml
# Jenkins installed directly on this same EC2 host as K3s:
API_SERVER="https://127.0.0.1:6443"
# If Jenkins runs on a separate host instead, use the K3s host DNS name:
# API_SERVER="https://YOUR_KUBERNETES_EC2_PUBLIC_DNS:6443"
TOKEN="$(kubectl -n trackit create token trackit-deployer --duration=24h)"
KUBECONFIG_FILE="$HOME/trackit-deployer.kubeconfig"
CA_FILE="$(mktemp)"
sudo cat /var/lib/rancher/k3s/server/tls/server-ca.crt > "$CA_FILE"
kubectl config set-cluster trackit \
  --server="$API_SERVER" \
  --certificate-authority="$CA_FILE" \
  --embed-certs=true --kubeconfig="$KUBECONFIG_FILE"
rm "$CA_FILE"
kubectl config set-credentials trackit-deployer \
  --token="$TOKEN" --kubeconfig="$KUBECONFIG_FILE"
kubectl config set-context trackit \
  --cluster=trackit --user=trackit-deployer --namespace=trackit \
  --kubeconfig="$KUBECONFIG_FILE"
kubectl config use-context trackit --kubeconfig="$KUBECONFIG_FILE"
chmod 600 "$KUBECONFIG_FILE"
unset TOKEN
```

Use the `API_SERVER` value for your topology: loopback for Jenkins installed directly on the K3s host, or the K3s host's DNS name (matching its `--tls-san`) for a separate Jenkins host. Copy this kubeconfig securely to the Jenkins credentials UI as the `trackit-kubeconfig` **secret file** credential. For example, copy it to your trusted workstation with `scp -i YOUR_KUBERNETES_KEY.pem ubuntu@YOUR_KUBERNETES_EC2_PUBLIC_IP:/home/ubuntu/trackit-deployer.kubeconfig .`, upload it in Jenkins, and remove the workstation copy. The token expires after 24 hours; generate a replacement and update the Jenkins credential when it expires. Never commit the kubeconfig or grant the pipeline a cluster-admin kubeconfig.

Before uploading, verify the kubeconfig's API server address without printing its token:

```bash
kubectl config view --kubeconfig="$KUBECONFIG_FILE" --minify \
  -o jsonpath='{.clusters[0].cluster.server}{"\n"}'
```

For Jenkins on a separate host, this must be `https://<KUBERNETES_EC2_PUBLIC_DNS>:6443` using the Kubernetes host's DNS name, not the Jenkins URL or its ports 8080/443. If `kubectl apply` returns an HTML Jenkins `/login` page or mentions `hudson.model.Hudson.Read`, the request is reaching Jenkins (or a proxy/login page), not the Kubernetes API. Correct the kubeconfig server address and re-upload it; do not bypass validation with `--validate=false`. If the address is correct but requests still reach Jenkins, check whether an HTTPS proxy is configured on the Jenkins agent and ensure the Kubernetes API host is bypassed by that proxy.

If Jenkins and K3s run directly on the same EC2 host, use `https://127.0.0.1:6443`, keep inbound port 6443 closed, and upload the resulting kubeconfig file to Jenkins as the `trackit-kubeconfig` secret-file credential. Test it on that host with `kubectl --kubeconfig="$KUBECONFIG_FILE" -n trackit get pods`; it should contact K3s rather than show a Jenkins login page. If Jenkins itself runs in a container, `127.0.0.1` points to that container, not the EC2 host; use a host-reachable address and secure networking instead.

For a separate Jenkins server, allow inbound TCP port 6443 on the **Kubernetes** EC2 security group from the Jenkins server's fixed public egress IP `/32` only. Do not expose the Kubernetes API to the whole internet. Ensure the Jenkins kubeconfig server address and K3s TLS certificate SAN both use the same DNS name. The Jenkins deployment role is namespace-scoped; namespace creation and secrets remain administrator tasks.

Install Trivy on the agent following Aqua Security's official installation instructions. Both image builds update their base OS packages. The scan stage blocks on fixable `CRITICAL` or `HIGH` vulnerabilities (`--ignore-unfixed`); findings without an upstream fix do not fail the deployment because the project cannot remediate them yet. Review findings and update base images/dependencies when fixes become available; do not remove the gate.

Push the project to `main` and run the Multibranch Pipeline. For each main-branch build, Jenkins pushes immutable build-number tags plus `latest`, applies the Kubernetes manifests, updates deployments to the build-number tags, and waits for both rollouts. If a scan fails, the push and deployment stages do not run. Build logs are available in the Jenkins job's **Console Output**.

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

If a pod is in `CreateContainerConfigError`, inspect its events for the missing Secret or ConfigMap:

```bash
kubectl -n trackit get pods
kubectl -n trackit describe pod POD_NAME
```

For a Grafana error naming `monitoring-auth`, create the Secret using the instructions in step 5, then wait for Grafana to restart. For `ImagePullBackOff`, inspect the current pod's events and image tag; pod names change between rollouts:

```bash
kubectl -n trackit describe pod POD_NAME
kubectl -n trackit get deployment ticket-api ticket-frontend \
  -o jsonpath='{range .items[*]}{.metadata.name}{": "}{.spec.template.spec.containers[0].image}{"\n"}{end}'
```

The referenced build-number tag must exist in the matching Docker Hub repository. This project expects both repositories to be public; if they are private, configure a Kubernetes `imagePullSecret` and reference it from both Deployments in `k8s/app.yaml`. `manifest unknown` means the tag was not pushed or does not match the deployment; an authorization/rate-limit error requires correcting registry access. Do not use `kubectl rollout undo` as a fix for a pull error; first correct the image or registry access and let Jenkins deploy the intended build.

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
