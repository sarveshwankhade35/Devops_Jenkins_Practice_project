pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
    }

    environment {
        API_IMAGE = 'docker.io/sarveshwankhade569/trackit-api'
        FRONTEND_IMAGE = 'docker.io/sarveshwankhade569/trackit-frontend'
    }

    stages {
        stage('Verify Docker access') {
            steps {
                sh '''
                    if ! docker info >/dev/null 2>&1; then
                        echo "ERROR: This Jenkins agent cannot access the Docker daemon."
                        echo "On Ubuntu, add the agent account to the docker group and restart the Jenkins service."
                        id
                        exit 1
                    fi
                '''
            }
        }

        stage('Checkout and test') {
            steps {
                sh '''
                    docker run --rm -v "$WORKSPACE/backend:/app" -w /app python:3.12-slim \
                      sh -c 'pip install --no-cache-dir -r requirements-dev.txt && pytest -q'
                    docker run --rm -v "$WORKSPACE/frontend:/app:ro" -w /app node:22-alpine \
                      node --check app.js
                '''
            }
        }

        stage('Build images') {
            steps {
                sh '''
                    docker build --pull --no-cache -t "$API_IMAGE:$BUILD_NUMBER" -t "$API_IMAGE:latest" backend
                    docker build --pull --no-cache -t "$FRONTEND_IMAGE:$BUILD_NUMBER" -t "$FRONTEND_IMAGE:latest" frontend
                '''
            }
        }

        stage('Scan images') {
            steps {
                sh '''
                    trivy image --ignore-unfixed --exit-code 1 --severity CRITICAL,HIGH "$API_IMAGE:$BUILD_NUMBER"
                    trivy image --ignore-unfixed --exit-code 1 --severity CRITICAL,HIGH "$FRONTEND_IMAGE:$BUILD_NUMBER"
                '''
            }
        }

        stage('Push to Docker Hub') {
            when {
                expression {
                    env.BRANCH_NAME == 'main' ||
                        ['main', 'origin/main', 'refs/remotes/origin/main'].contains(env.GIT_BRANCH)
                }
            }
            steps {
                withCredentials([usernamePassword(
                    credentialsId: 'dockerhub-creds',
                    usernameVariable: 'DOCKERHUB_USER',
                    passwordVariable: 'DOCKERHUB_TOKEN'
                )]) {
                    sh '''
                        set +x
                        trap 'docker logout >/dev/null 2>&1 || true' EXIT
                        printf '%s' "$DOCKERHUB_TOKEN" | docker login --username "$DOCKERHUB_USER" --password-stdin
                        docker push "$API_IMAGE:$BUILD_NUMBER"
                        docker push "$API_IMAGE:latest"
                        docker push "$FRONTEND_IMAGE:$BUILD_NUMBER"
                        docker push "$FRONTEND_IMAGE:latest"
                    '''
                }
            }
        }

        stage('Deploy to Kubernetes') {
            when {
                expression {
                    env.BRANCH_NAME == 'main' ||
                        ['main', 'origin/main', 'refs/remotes/origin/main'].contains(env.GIT_BRANCH)
                }
            }
            steps {
                withCredentials([file(credentialsId: 'trackit-kubeconfig', variable: 'KUBECONFIG')]) {
                    sh '''
                        sed -i "s|image: .*trackit-api:latest|image: $API_IMAGE:$BUILD_NUMBER|" k8s/app.yaml
                        sed -i "s|image: .*trackit-frontend:latest|image: $FRONTEND_IMAGE:$BUILD_NUMBER|" k8s/app.yaml
                        kubectl apply -f k8s/postgres.yaml
                        kubectl apply -f k8s/app.yaml
                        kubectl -n trackit rollout status deployment/ticket-api --timeout=180s
                        kubectl -n trackit rollout status deployment/ticket-frontend --timeout=180s
                    '''
                }
            }
        }
    }

    post {
        always {
            script {
                if (sh(script: 'docker info >/dev/null 2>&1', returnStatus: true) == 0) {
                    sh '''
                        for image in "$API_IMAGE:$BUILD_NUMBER" "$API_IMAGE:latest" \
                                     "$FRONTEND_IMAGE:$BUILD_NUMBER" "$FRONTEND_IMAGE:latest"; do
                            if docker image inspect "$image" >/dev/null 2>&1; then
                                docker image rm "$image"
                            fi
                        done
                        docker image prune -f
                    '''
                } else {
                    echo 'Skipping Docker image cleanup because this agent cannot access the Docker daemon.'
                }
            }
        }
    }
}
