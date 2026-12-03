# Earth Data Hub

A browser-based geospatial data discovery and collection interface with three main workflows:

1. **Geospatial assistant** — interact with the GeoHarmonizer chat assistant for geospatial data exploration.
2. **Satellite availability** — select an area of interest (AOI) and check Sentinel-2 availability in the browser. PlanetScope and Landsat use catalog dry runs on HPC.
3. **HPC collection** — choose Sentinel-2, PlanetScope, or Landsat in Job Setup, then submit and monitor the job through [Tapis](https://tapis-project.github.io/live-docs/?service=Jobs).

## Documentation

| Document | What it covers |
| --- | --- |
| [HOW_TO_USE.md](HOW_TO_USE.md) | Using the assistant, selecting an AOI, checking satellite availability, and submitting Tapis jobs. |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup and pull request expectations. |
| [docs/TESTING.md](docs/TESTING.md) | How a change is verified before merge and before deployment. |
| [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md) | What must be complete before a public release. |
| [docs/MAINTAINER_ROLES.md](docs/MAINTAINER_ROLES.md) | Who is responsible for review, release, security, and deployment. |
| [SECURITY.md](SECURITY.md) | Reporting a vulnerability, and the security properties of a browser-side application. |

## Architecture

```text
┌───────────────────────────────────────────────────────────────┐
│                 Earth Data Hub (React + Vite)                 │
│                                                               │
│   Chat Assistant │ AOI / Availability │ Tapis Jobs            │
└────────┬─────────────────┬──────────────────┬─────────────────┘
         │ HTTP            │ HTTP             │ HTTPS
         │                 │                  │
 ┌───────▼────────┐ ┌──────▼──────────┐ ┌─────▼──────────────┐
 │ GeoHarmonizer  │ │  Availability   │ │   Tapis Tenant    │
 │ Chat Service   │ │  STAC Service   │ │  Systems / Jobs   │
 └────────────────┘ └─────────────────┘ └─────────┬──────────┘
                                                  │ runs
                                         ┌────────▼──────────┐
                                         │  GeoHarmonizer   │
                                         │  Collection Job  │
                                         └───────────────────┘
```

## Project Layout

| Path | What it is |
| --- | --- |
| `src/components/` | Main UI components for the map, AOI selection, chat, availability, and job submission. |
| `src/services/` | Service integrations for the GeoHarmonizer assistant, satellite availability, and Tapis APIs. |
| `src/hooks/` | React hooks supporting the map and application workflows. |
| `src/state/` | Shared application state and configuration. |
| `src/utils/` | Utility functions used across the frontend. |
| `src/App.jsx` | Main Earth Data Hub application component. |
| `collectors/` | PlanetScope and Landsat batch collectors, Apptainer recipe, and Tapis app definitions. |

## Submit a collection job

Select an AOI on the map, open **Job Setup**, and choose a **Collection type**. Set the date range, cloud limit, maximum scene count, and output path. Choose a Tapis execution system and queue, review **Job Arguments**, and click **Submit Collection Job**. Use **Jobs** to monitor the submission.

| Collection type | Tapis app | Output |
| --- | --- | --- |
| Sentinel-2 | `geoharmonizer-collect` | Zarr store with selectable bands, target EPSG, and optional solar-day grouping. |
| PlanetScope | `geoharmonizer-planetscope-collect` | AOI-clipped PSScene GeoTIFFs and UDM2 masks under `downloads/`, plus `collection.json` with the order ID and footprint coverage. |
| Landsat 8/9 | `geoharmonizer-landsat-collect` | Selected Collection 2 Level-2 band and QA GeoTIFFs organized by scene, plus `collection.json`. The AOI selects intersecting scenes. Files retain the original scene extent and projection. |

The PlanetScope collector searches up to 800 eligible scenes for the selected AOI, date range, and scene cloud-cover limit. It prioritizes scenes that add the most AOI coverage and aims for at least 95% combined footprint coverage within the requested scene limit. The Landsat 8/9 collector searches the public Collection 2 Level-2 catalog and ranks matching scenes by cloud cover. [Microsoft Planetary Computer Landsat Collection 2](https://planetarycomputer.microsoft.com/dataset/landsat-c2-l2)

For PlanetScope and Landsat, dates include both endpoints in UTC. Submit a **Dry run** to write `dry-run.json` with the selected scenes before collecting imagery. PlanetScope starts in dry-run mode. For a live run, clear **Dry run** and use an output directory, such as `./output/planetscope` or `./output/landsat`. Relative paths are under the Tapis job working directory and follow the tenant's archive settings. Use a persistent absolute execution-system path when you need a subsequent PlanetScope job to resume a saved order.

### Get a Planet API key first

1. Sign in to your **Planet Labs** account and copy your API key from your account's **My Settings**. Confirm your account can search and order the PlanetScope surface reflectance and UDM2 bundle. [Planet Labs API key instructions](https://docs.planet.com/develop/authentication/#obtaining-your-api-key)
2. On the HPC execution system, sign in as the Unix user that runs your Tapis jobs. Save the key in `~/.config/geoharmonizer/planet-api-key` using the commands below. The prompt hides the key as you paste it.

   ```bash
   install -d -m 700 "$HOME/.config/geoharmonizer"
   (
     umask 077
     key_file="$HOME/.config/geoharmonizer/planet-api-key"
     touch "$key_file" && chmod 600 "$key_file" || exit 1
     read -rs -p 'Planet API key: ' planet_key || exit 1
     printf '\n' >&2
     printf '%s\n' "$planet_key" > "$key_file"
   )
   ```

3. Select **PlanetScope** in Earth Data Hub and submit a dry run to verify catalog access. PlanetScope uses the key for both dry runs and live orders. A live order uses your Planet quota. Sentinel-2 and Landsat work without a Planet key.

Keep the key in the private file on the worker. The browser form, job arguments, chat, logs, and repository are inappropriate places for it. PlanetScope jobs must run under each submitter's own HPC account with their home directory available inside Apptainer. A shared execution account would give jobs access to the same Planet credentials.

If a PlanetScope job stops after placing an order, rerun the same request with the same persistent output directory to resume from the order ID in `collection.json`. If the receipt has an order name but no ID, look up that name in Planet Orders before retrying to avoid duplicate quota use.

## Install the PlanetScope and Landsat Tapis apps

The two apps share a collector image. A tenant operator must build the image, place it on the selected execution systems, and register both app definitions before users can submit the new job types. Sentinel-2 uses the existing app.

1. From the repository root, build and smoke-test the image with Apptainer.

   ```bash
   apptainer build --fakeroot earth-data-hub-collect.sif collectors/collect.def
   apptainer run earth-data-hub-collect.sif --help
   ```

2. Copy the SIF to an absolute path readable on the HPC workers. In each JSON file in `collectors/apps/`, set `containerImage` to that path. Register the two definitions in the UI's Tapis tenant through **Apps → New app → JSON editor** or `POST /v3/apps`. Keep the IDs and version `1.0.0` shown in Job Setup. Grant users access to both apps and an appropriate execution system and queue. [Tapis app registration examples](https://tapis-project.github.io/tutorials/Materials/system-and-app-definitions/)
3. Verify that compute nodes can reach Planet's Data, Orders, and delivery endpoints or Microsoft's STAC, SAS token, and Azure Blob endpoints for the jobs they run. Test Landsat and PlanetScope with **Dry run** before enabling live collection. Deploy the updated frontend using the procedure below.

## Quick Start

Install dependencies:

```bash
npm install
```

Start the development server:

```bash
npm run dev
```

Build for production:

```bash
npm run build
```

## Deploying to Tapis Pods

The image serves the built SPA with nginx on **port 5000**, which is the port Tapis Pods route to. If your pod definition uses a different `networking.port`, override it at run time — no rebuild needed:

```
-e PORT=8080
```

Build and push for the **cluster's architecture**. A plain `docker build` on an Apple Silicon Mac produces a linux/arm64 image that the x86_64 pod hosts cannot run, and the failure surfaces as a 502 from the ingress:

```bash
docker buildx build --platform linux/amd64 \
  --build-arg VITE_TAPIS_API_URL=https://icicle.tapis.io \
  --build-arg VITE_SLURM_ACCOUNT=<account> \
  --build-arg VITE_USE_MOCK_SERVICES=false \
  --build-arg VITE_AVAILABILITY_API_URL=https://<availability-host> \
  --build-arg VITE_CHAT_API_URL=https://<assist-host> \
  -t <registry>/geoharmonizer-ui:<tag> --push .
```

`VITE_*` values are inlined into the bundle at build time, so they must be passed as `--build-arg`. Setting them on the running container does nothing.

### Checking a failed deploy

```
curl -s https://tapis.io/v3/pods/<pod_id>       -H "X-Tapis-Token: $TOKEN"  # status
curl -s https://tapis.io/v3/pods/<pod_id>/logs  -H "X-Tapis-Token: $TOKEN"  # container logs
```

A 502 means the ingress reached the pod but nothing answered on the routed port: wrong port, wrong image architecture, or a container that exited.

## Tech Stack

- **Frontend:** React + Vite
- **Geospatial:** Interactive map and AOI selection
- **Assistant:** GeoHarmonizer chat service
- **Satellite availability:** GeoHarmonizer STAC availability service
- **HPC:** Tapis + GeoHarmonizer collection jobs
- **Deployment:** Docker + Nginx

## Acknowledgements

*National Science Foundation (NSF) funded AI institute for Intelligent Cyberinfrastructure with Computational Learning in the Environment (ICICLE) (OAC 2112606).*

## Issue Reporting

Please report issues through the GitHub Issues page for this repository.
