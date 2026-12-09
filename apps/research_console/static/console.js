// Nexus Tensor Alpha research console.
//
// Read-only by construction: this file only issues GET requests to the routes listed in
// CONSOLE_ENDPOINTS. tests/integration/test_research_console.py parses this list and checks
// every entry against the API's registered GET routes.

"use strict";

const CONSOLE_ENDPOINTS = {
  manifest: "/system/manifest",
  health: "/system/health/details",
  inventory: "/system/artifact-inventory",
  eligibility: "/portfolio/signal-eligibility",
  queue: "/reviews/queue",
  proposals: "/portfolio/proposals",
  paperTrades: "/portfolio/paper-trades",
  runs: "/monitoring/run-summaries/recent",
  failures: "/monitoring/failures/recent",
};

const $ = (selector) => document.querySelector(selector);

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function shortId(value) {
  const text = String(value ?? "");
  const [prefix, rest] = text.includes("_") ? [text.slice(0, text.indexOf("_")), text.slice(text.indexOf("_") + 1)] : ["", text];
  return prefix ? `${prefix}_${rest.slice(0, 8)}` : rest.slice(0, 12);
}

function isoMinute(value) {
  if (!value) return "—";
  return String(value).replace("T", " ").replace(/:\d\d(\.\d+)?Z$/, "Z").replace(/Z$/, "");
}

function stopTagClass(stopKind) {
  if (stopKind === "blocked") return "tag--blocked";
  if (stopKind === "awaiting_review") return "tag--review";
  return "tag--eligible";
}

async function fetchData(path) {
  const response = await fetch(path, { method: "GET", headers: { Accept: "application/json" } });
  if (!response.ok) return null;
  const payload = await response.json();
  return payload.data ?? null;
}

function emptyRow(columns, message) {
  return `<tr class="empty"><td colspan="${columns}">${escapeHtml(message)}</td></tr>`;
}

function renderMasthead(manifest, health) {
  // Show only the tail of the artifact root so screen shares do not expose home paths;
  // the full path stays available on hover.
  const root = manifest?.artifact_root ?? "";
  const tail = root.split("/").filter(Boolean).slice(-2).join("/");
  $("#artifact-root").textContent = root ? `…/${tail}` : "—";
  $("#artifact-root").title = root;
  const status = health?.status ?? "unknown";
  $("#health-status").textContent = `${status}${health ? ` · ${health.open_alert_count} open alerts` : ""}`;
  const dot = $("#health-dot");
  dot.className = "dot";
  dot.classList.add(status === "ok" ? "dot--ok" : status === "fail" ? "dot--fail" : "dot--warn");
  $("#loaded-at").textContent = isoMinute(new Date().toISOString());
}

function renderPipeline(inventory) {
  const stages = inventory?.stages ?? [];
  $("#pipeline").innerHTML = stages
    .map((stage, index) => {
      const gate = stage.stage === "eligibility" ? " pipeline__stage--gate" : "";
      return `<li class="pipeline__stage${gate}" data-stage="${escapeHtml(stage.stage)}">
        <span class="pipeline__index">${String(index + 1).padStart(2, "0")}</span>
        <span class="pipeline__count">${escapeHtml(stage.artifact_count)}</span>
        <span class="pipeline__label">${escapeHtml(stage.label)}</span>
      </li>`;
    })
    .join("");
}

function renderGate(eligibility) {
  const items = eligibility?.items ?? [];
  $("#gate-tally").innerHTML = `
    <div class="tally__item tally__item--blocked"><span class="tally__value">${eligibility?.blocked_total ?? 0}</span><span class="tally__label">blocked</span></div>
    <div class="tally__item tally__item--review"><span class="tally__value">${eligibility?.awaiting_review_total ?? 0}</span><span class="tally__label">awaiting review</span></div>
    <div class="tally__item tally__item--eligible"><span class="tally__value">${eligibility?.eligible_total ?? 0}</span><span class="tally__label">eligible</span></div>`;
  const body = $("#gate-table tbody");
  if (!items.length) {
    body.innerHTML = emptyRow(6, "No eligibility decisions yet. Run `make demo` to produce one.");
    return;
  }
  body.innerHTML = items
    .map((decision) => {
      const reasons = decision.reasons
        .map((detail) => `<span class="tag ${stopTagClass(decision.stop_kind)}" title="${escapeHtml(detail.message)}">${escapeHtml(detail.reason)}</span>`)
        .join("");
      const waived = decision.waived_reasons
        .map((detail) => `<span class="tag tag--waived" title="waived by audited override">${escapeHtml(detail.reason)}</span>`)
        .join("");
      return `<tr data-outcome="${escapeHtml(decision.outcome)}">
        <td class="id">${escapeHtml(shortId(decision.signal_id))}</td>
        <td><span class="tag ${stopTagClass(decision.stop_kind)}">${escapeHtml(decision.outcome)}</span></td>
        <td>${escapeHtml(decision.stop_kind)}</td>
        <td>${reasons}${waived}${!reasons && !waived ? "—" : ""}</td>
        <td>${escapeHtml(decision.policy_version)}</td>
        <td class="num">${escapeHtml(isoMinute(decision.as_of_time))}</td>
      </tr>`;
    })
    .join("");
}

function renderQueue(queue) {
  const items = queue?.items ?? [];
  if (!items.length) {
    $("#queue").innerHTML = `<li class="queue__empty">Queue is empty.</li>`;
    return;
  }
  $("#queue").innerHTML = items
    .slice(0, 6)
    .map((item) => {
      const recommendation = item.action_recommendation?.recommended_outcome ?? "—";
      return `<li class="queue__item">
        <div class="queue__meta">
          <span class="tag">${escapeHtml(item.target_type)}</span>
          <span>${escapeHtml(item.queue_status)}</span>
          <span>· recommends ${escapeHtml(recommendation)}</span>
        </div>
        <p class="queue__title">${escapeHtml(item.title)}</p>
        <p class="queue__summary">${escapeHtml(item.action_recommendation?.summary ?? item.summary)}</p>
      </li>`;
    })
    .join("");
}

function renderProposals(proposals) {
  const items = proposals?.items ?? [];
  const body = $("#proposals-table tbody");
  if (!items.length) {
    body.innerHTML = emptyRow(5, "No proposals persisted.");
    return;
  }
  body.innerHTML = items
    .map(
      (proposal) => `<tr>
        <td class="id" title="${escapeHtml(proposal.name)}">${escapeHtml(shortId(proposal.portfolio_proposal_id))}</td>
        <td>${escapeHtml(proposal.status)}</td>
        <td class="num">${proposal.position_ideas.length}</td>
        <td class="num">${proposal.blocking_issues.length}</td>
        <td class="num">${(proposal.signal_eligibility_decision_ids ?? []).length}</td>
      </tr>`,
    )
    .join("");
}

function renderPaperTrades(paperTrades) {
  const items = paperTrades?.items ?? [];
  const body = $("#paper-table tbody");
  if (!items.length) {
    body.innerHTML = emptyRow(5, "No paper trades. Trades exist only after explicit proposal approval.");
    return;
  }
  const usd = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
  body.innerHTML = items
    .map(
      (trade) => `<tr>
        <td class="id">${escapeHtml(shortId(trade.paper_trade_id))}</td>
        <td>${escapeHtml(trade.symbol)}</td>
        <td>${escapeHtml(trade.side)}</td>
        <td>${escapeHtml(trade.status)}</td>
        <td class="num">${usd.format(trade.notional_usd)}</td>
      </tr>`,
    )
    .join("");
}

function renderRuns(runs, failures) {
  const items = runs?.items ?? [];
  const body = $("#runs-table tbody");
  $("#alerts-note").textContent = failures
    ? `${failures.total_runs} runs needing attention · ${failures.total_alerts} alerts recorded`
    : "";
  if (!items.length) {
    body.innerHTML = emptyRow(6, "No run summaries yet.");
    return;
  }
  body.innerHTML = items
    .slice(0, 8)
    .map((run) => {
      const statusClass = run.status === "succeeded" ? "tag--eligible" : run.status === "failed" ? "tag--blocked" : "tag--review";
      const artifacts = Object.values(run.produced_artifact_counts ?? {}).reduce((sum, count) => sum + count, 0);
      return `<tr>
        <td>${escapeHtml(run.workflow_name)}</td>
        <td>${escapeHtml(run.service_name)}</td>
        <td><span class="tag ${statusClass}">${escapeHtml(run.status)}</span></td>
        <td>${run.attention_reasons.map((reason) => `<span class="tag">${escapeHtml(reason)}</span>`).join("") || "—"}</td>
        <td class="num">${artifacts}</td>
        <td class="num">${escapeHtml(isoMinute(run.completed_at))}</td>
      </tr>`;
    })
    .join("");
}

async function loadConsole() {
  const entries = Object.entries(CONSOLE_ENDPOINTS);
  const results = await Promise.all(entries.map(([, path]) => fetchData(path).catch(() => null)));
  const data = Object.fromEntries(entries.map(([key], index) => [key, results[index]]));
  renderMasthead(data.manifest, data.health);
  renderPipeline(data.inventory);
  renderGate(data.eligibility);
  renderQueue(data.queue);
  renderProposals(data.proposals);
  renderPaperTrades(data.paperTrades);
  renderRuns(data.runs, data.failures);
  document.body.dataset.loaded = "true";
}

$("#refresh").addEventListener("click", () => {
  loadConsole();
});

loadConsole();
