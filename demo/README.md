# TheLook search lab

A demo web app to compare search types on the Spanner database `thelook`. Next to the results it shows the real execution plan and the SQL.

| Mode | What it does |
|---|---|
| Auto | Chooses Shop by event, Hybrid + graph or Hybrid, and shows why |
| Text | Finds words in the product name |
| Vector | Finds products with a similar meaning |
| Hybrid | Combines both lists by position |
| Hybrid + graph | Also moves up brands and categories the shopper ordered, and popular products |
| Shop by event | The graph knows what an event needs, such as a ski trip. Finds products for each need |

If a question has an event and a product type ("jacket for skiing"), the app searches only that type and prefers what the event needs.

**Example questions** on the page fills the search box with a ready question. The list is in `static/examples.json`.

"Also ordered" under a result runs a pure graph query.

## Architecture

![A question goes from the search page through four steps in the app: read the question, find the event, choose the mode, search and rank. Spanner runs the search and the graph. Claude, Gemini and AI Commerce Search are used only in some cases.](architecture.svg)

- Green lines: every search. Grey lines: only in some cases. Dashed lines: loading data, not during a search.
- Every search ends in Spanner, even with AI Commerce Search: Spanner does the graph part and adds names and prices.
- Not shown: the app also reads the events and checks for past orders in Spanner before the search.

## Run in Google Cloud Shell

You are already signed in to Google there.

```bash
cd demo
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

Then click **Web Preview**, **Preview on port 8080**.

## Run on your computer

Needs Python 3.12 or newer and the gcloud CLI. Sign in first, use the same commands, then open http://localhost:8080.

```bash
gcloud auth application-default login
```

The first start downloads the embedding model (83 MB).

## Spanner or AI Commerce Search

**Search with** chooses what finds the products: Spanner or Google AI Commerce Search. The graph part always runs in Spanner:

- **Hybrid + graph**: AI Commerce Search finds up to 100 products. Spanner moves up what fits the shopper.
- **Shop by event**: one AI Commerce Search request for each need, or two if few products are found. Spanner removes products the shopper already has. Answers are remembered for 10 minutes, because each search can cost money.
- **Also ordered** is a pure graph query, so it uses only Spanner.

About AI Commerce Search:

- AI Commerce Search has no separate text or vector search. Text turns query expansion off (no related products are added). Vector and Hybrid turn it on, so they give the same results.
- Price, department and stock are sent as filters. It finds the product type itself.
- It returns product IDs. The app then reads up to 20 products by key from Spanner. It has no execution plan of its own; the page shows its time and the request.
- The catalog is a copy (`tlooker.retail_products`), so price and stock can differ from Spanner until the next import.

It needs the API `retail.googleapis.com` and the role `roles/retail.viewer`; `deploy.sh` sets up both. To use another catalog, set `COMMERCE_SERVING_CONFIG`; `off` hides it.

## Gemini decision model

Auto mode uses simple rules first. If they are unsure about the event, the app asks `gemini-decision-2` on Google Cloud. The model chooses between the closest events, and says if the shopper's taste matters. After 1 second, or after an error, the search goes on with the rules.

It needs the API `aiplatform.googleapis.com` and the role `roles/aiplatform.user`; `deploy.sh` sets up both. The model is a preview version and each call costs money. `DECISION_LOCATION` is `eu` by default; `us`, `global` and `off` also work.

To compare rules and Gemini on the test questions: `python compare_deciders.py`.

## Claude (optional)

The app reads price, department, product type and stock from the question with free built-in rules. Claude can do this too, and understands more languages and phrases. It can also explain the execution plan. Sign in or set a key before you start the app:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

To set a key without showing it or saving it in the shell history:

```bash
read -rs ANTHROPIC_API_KEY && export ANTHROPIC_API_KEY
```

If Claude says that the key is not scoped to a workspace, also set the workspace ID from the Claude Console:

```bash
export ANTHROPIC_WORKSPACE_ID=wrkspc_...
```

Each use of Claude costs money on your Anthropic account. Never commit the key.

## Deploy to Cloud Run

Needs billing on the project. In Cloud Shell:

```bash
./deploy.sh
```

The script creates a private service `thelook-search` in `europe-west4`. The app can only read the Spanner database, use Gemini and search the product catalog. The Claude key is stored in Secret Manager. To open the app:

```bash
gcloud run services proxy thelook-search --region=europe-west4 --port=8080
```

To remove the service:

```bash
gcloud run services delete thelook-search --region=europe-west4
```

### Deploy automatically after a merge

Run once, after `./deploy.sh`:

```bash
./setup_github_deploy.sh
```

Then add the variable that the script prints in GitHub. From then on, each merge to `main` that changes `demo/` is tested and deployed by `.github/workflows/demo.yml`.

## Built for large scale

| Part | How |
|---|---|
| Events and product words | Rows in Spanner, not code. Change `data/*.json`, run `load_knowledge.py`. The app sees changes within 5 minutes |
| Finding the event | By meaning, in memory. No extra database call |
| Search | Text and vector indexes. Every list has a fixed limit. Shop by event reads categories with up to 1,000 products directly, because that is faster and misses nothing |
| Popularity | Calculated in advance. Run `load_popularity.py` daily |
| Past orders | Reads one row, remembered for 5 minutes |
| Execution plan | Only when the request has `"details": true`. Real shops should leave it out |
| App copies | No local state. `MAX_INSTANCES=50 MIN_INSTANCES=2 ./deploy.sh` changes the limits |

Before real traffic: move from the free Spanner instance to a paid one with autoscaling, run a load test, and move popularity to a scheduled job.

## Tests

```bash
docker run -d -p 9020:9020 gcr.io/cloud-spanner-emulator/emulator
SPANNER_API=http://localhost:9020/v1/ python -m unittest
```

`test_quality.py` checks how often the app understands the questions in `data/test_questions.json`. Add real shopper questions there.

## Settings

`SPANNER_PROJECT`, `SPANNER_INSTANCE`, `SPANNER_DATABASE`, `PORT` and `MODEL_DIR` are optional environment variables.

The app has no login and listens only on your own machine. On Cloud Run, Google checks who may open it. Do not make that service public.

## Set up the search data again

For a new database: run `spanner/thelook_graph.sql`, load the data, add the columns and text index from `spanner/search_indexes.sql`, run `python load_embeddings.py`, create the vector index, run `spanner/search_knowledge.sql`, then `python load_knowledge.py` and `python load_popularity.py`.

