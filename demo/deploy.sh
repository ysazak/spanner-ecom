#!/usr/bin/env bash
# Deploys the demo to Cloud Run as a private service. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")"

PROJECT="${SPANNER_PROJECT:-project-573dc2c3-5486-4226-928}"
INSTANCE="${SPANNER_INSTANCE:-ecom-contextual-layer}"
DATABASE="${SPANNER_DATABASE:-thelook}"
REGION="${REGION:-europe-west4}"
SERVICE=thelook-search
SECRET=anthropic-api-key
export CLOUDSDK_CORE_PROJECT="$PROJECT"

ME="$(gcloud config get-value account 2>/dev/null)"
[ -n "$ME" ] || { echo "Sign in first: gcloud auth login"; exit 1; }
[ "$(gcloud billing projects describe "$PROJECT" --format='value(billingEnabled)')" = "True" ] ||
  { echo "Billing is off for $PROJECT. Turn it on: https://console.cloud.google.com/billing"; exit 1; }
echo "Project: $PROJECT   Account: $ME   Region: $REGION"

# New accounts and roles can need some seconds before other commands see them.
retry() {
  for i in 1 2 3 4 5 6; do
    if "$@" >/dev/null 2>/tmp/deploy-error; then return 0; fi
    sleep 10
  done
  cat /tmp/deploy-error >&2
  return 1
}

echo "1/5 Turning on the Google services"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com iam.googleapis.com aiplatform.googleapis.com retail.googleapis.com

echo "2/5 Creating two service accounts: one to run the app, one to build it"
RUN_SA="$SERVICE-run@$PROJECT.iam.gserviceaccount.com"
BUILD_SA="$SERVICE-build@$PROJECT.iam.gserviceaccount.com"
for name in run build; do
  gcloud iam service-accounts describe "$SERVICE-$name@$PROJECT.iam.gserviceaccount.com" >/dev/null 2>&1 ||
    gcloud iam service-accounts create "$SERVICE-$name" --display-name="TheLook search demo ($name)"
done

echo "3/5 Giving access: the app can read the database $DATABASE, use Gemini, and search the product catalog"
retry gcloud spanner databases add-iam-policy-binding "$DATABASE" --instance="$INSTANCE" \
  --member="serviceAccount:$RUN_SA" --role=roles/spanner.databaseReader
retry gcloud projects add-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:$RUN_SA" --role=roles/aiplatform.user --condition=None
retry gcloud projects add-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:$RUN_SA" --role=roles/retail.viewer --condition=None
retry gcloud projects add-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:$BUILD_SA" --role=roles/run.builder --condition=None

echo "4/5 Claude key"
if ! gcloud secrets describe "$SECRET" >/dev/null 2>&1; then
  read -rsp "Paste your Claude API key and press Enter (or only Enter to skip): " KEY; echo
  if [ -n "$KEY" ]; then
    printf %s "$KEY" | gcloud secrets create "$SECRET" --replication-policy=automatic --data-file=-
  fi
  unset KEY
  if [ -z "${ANTHROPIC_WORKSPACE_ID:-}" ]; then
    read -rp "Claude workspace ID, wrkspc_... (only if your key needs one, or press Enter): " ANTHROPIC_WORKSPACE_ID
  fi
fi
CLAUDE=(--clear-secrets)
if gcloud secrets describe "$SECRET" >/dev/null 2>&1; then
  retry gcloud secrets add-iam-policy-binding "$SECRET" \
    --member="serviceAccount:$RUN_SA" --role=roles/secretmanager.secretAccessor
  CLAUDE=(--set-secrets="ANTHROPIC_API_KEY=$SECRET:latest")
fi

VARS="SPANNER_PROJECT=$PROJECT,SPANNER_INSTANCE=$INSTANCE,SPANNER_DATABASE=$DATABASE,DECISION_LOCATION=${DECISION_LOCATION:-eu}"
if [ -n "${ANTHROPIC_WORKSPACE_ID:-}" ]; then VARS+=",ANTHROPIC_WORKSPACE_ID=$ANTHROPIC_WORKSPACE_ID"; fi

echo "5/5 Building and deploying (this takes some minutes)"
gcloud run deploy "$SERVICE" --source=. --region="$REGION" --quiet \
  --service-account="$RUN_SA" \
  --build-service-account="projects/$PROJECT/serviceAccounts/$BUILD_SA" \
  --no-allow-unauthenticated --memory=1Gi --cpu=1 --concurrency=16 \
  --min-instances="${MIN_INSTANCES:-0}" --max-instances="${MAX_INSTANCES:-3}" \
  --update-env-vars="$VARS" \
  "${CLAUDE[@]}"
gcloud run services add-iam-policy-binding "$SERVICE" --region="$REGION" \
  --member="user:$ME" --role=roles/run.invoker >/dev/null

cat <<EOF

Done. The app is private. To open it, run:

  gcloud run services proxy $SERVICE --project=$PROJECT --region=$REGION --port=8080

Then open Web Preview on port 8080 (Cloud Shell) or http://localhost:8080 (your computer).
EOF
