#!/usr/bin/env bash
# One-time setup: lets GitHub Actions deploy the demo when code is merged to main.
# No Google key is stored in GitHub. Run demo/deploy.sh first. Safe to run again.
set -euo pipefail

PROJECT="${SPANNER_PROJECT:-project-573dc2c3-5486-4226-928}"
REGION="${REGION:-europe-west4}"
SERVICE=thelook-search
REPO=ysazak/spanner-ecom
REPO_ID=1510543141
POOL=github
PROVIDER=spanner-ecom
export CLOUDSDK_CORE_PROJECT="$PROJECT"

gcloud run services describe "$SERVICE" --region="$REGION" >/dev/null 2>&1 ||
  { echo "The service $SERVICE does not exist yet. Run ./deploy.sh first."; exit 1; }

retry() {
  for i in 1 2 3 4 5 6; do
    if "$@" >/dev/null 2>/tmp/setup-error; then return 0; fi
    sleep 10
  done
  cat /tmp/setup-error >&2
  return 1
}

echo "1/3 Turning on the Google services"
gcloud services enable iamcredentials.googleapis.com sts.googleapis.com iam.googleapis.com

echo "2/3 Creating the deploy account"
DEPLOY_SA="$SERVICE-deploy@$PROJECT.iam.gserviceaccount.com"
gcloud iam service-accounts describe "$DEPLOY_SA" >/dev/null 2>&1 ||
  gcloud iam service-accounts create "$SERVICE-deploy" --display-name="TheLook search demo (GitHub deploy)"
for role in roles/run.sourceDeveloper roles/serviceusage.serviceUsageConsumer; do
  retry gcloud projects add-iam-policy-binding "$PROJECT" \
    --member="serviceAccount:$DEPLOY_SA" --role="$role" --condition=None
done
for name in run build; do
  retry gcloud iam service-accounts add-iam-policy-binding \
    "$SERVICE-$name@$PROJECT.iam.gserviceaccount.com" \
    --member="serviceAccount:$DEPLOY_SA" --role=roles/iam.serviceAccountUser
done

echo "3/3 Trusting only the main branch of $REPO"
gcloud iam workload-identity-pools describe "$POOL" --location=global >/dev/null 2>&1 ||
  gcloud iam workload-identity-pools create "$POOL" --location=global --display-name="GitHub"
gcloud iam workload-identity-pools providers describe "$PROVIDER" \
  --workload-identity-pool="$POOL" --location=global >/dev/null 2>&1 ||
  gcloud iam workload-identity-pools providers create-oidc "$PROVIDER" \
    --workload-identity-pool="$POOL" --location=global \
    --issuer-uri="https://token.actions.githubusercontent.com" \
    --attribute-mapping="google.subject=assertion.sub,attribute.repository_id=assertion.repository_id" \
    --attribute-condition="assertion.repository_id == '$REPO_ID' && assertion.ref == 'refs/heads/main'"
NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
retry gcloud iam service-accounts add-iam-policy-binding "$DEPLOY_SA" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$NUMBER/locations/global/workloadIdentityPools/$POOL/attribute.repository_id/$REPO_ID"

cat <<EOF

Done. Last step, in GitHub:
1. Open https://github.com/$REPO/settings/variables/actions/new
2. Name:   GCP_WIF_PROVIDER
3. Value:  projects/$NUMBER/locations/global/workloadIdentityPools/$POOL/providers/$PROVIDER
EOF
