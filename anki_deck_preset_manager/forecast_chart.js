/*
 * Adapter for the bundled Anki Desktop 26.09.5 Stats route.
 * Native FutureDue.svelte, HistogramGraph.svelte and histogram-graph.ts
 * supply the bars, axes, colors, and sizing. This page overlays the
 * forecast trend lines and shows grouped counts using cards per study day.
 */
(() => {
    if (location.pathname !== "/graphs") return;

    let { days, zeroNew, firstDate, generation, graphs, trends: fits, bucketWidth, scaleAnchor } = forecastPayload;
    const { preferences, nativeTitle, title, renderTimeoutMs } = forecastPayload;
    const fetchNative = window.fetch.bind(window);
    window.fetch = (input, options) => {
        const url = new URL(input instanceof Request ? input.url : input, location.href);
        const method = options?.method ?? (input instanceof Request ? input.method : "GET");
        if (method !== "POST" || url.origin !== location.origin) return fetchNative(input, options);
        const replies = {
            "/_anki/graphs": graphs,
            "/_anki/getGraphPreferences": preferences,
            "/_anki/setGraphPreferences": "",
        };
        if (!Object.hasOwn(replies, url.pathname)) {
            if (url.pathname !== "/_anki/i18nResources") return fetchNative(input, options);
            // i18n is the one shared application RPC the page actually needs.
            // An aborted forecast startup must not open Anki's blocking alert.
            return fetchNative(input, options).catch(error => {
                if (error.name !== "TypeError") throw error;
                return fetchNative(input, options).catch(retryError => {
                    if (retryError.name !== "TypeError") throw retryError;
                    console.warn("Forecast could not load Anki translations", retryError);
                    throw new DOMException("Forecast translations unavailable", "AbortError");
                });
            });
        }
        const bytes = Uint8Array.from(atob(replies[url.pathname]), char => char.charCodeAt(0));
        return Promise.resolve(new Response(bytes, {
            headers: { "Content-Type": "application/binary" }
        }));
    };

    document.addEventListener("DOMContentLoaded", () => {
        const loadingStyle = document.createElement("style");
        loadingStyle.textContent = "html:not([data-forecast-visible]) body { visibility: hidden; }";
        document.head.append(loadingStyle);
    });

    const svgNamespace = "http://www.w3.org/2000/svg";
    const introductionColor = "#398dce";
    const followUpColor = "#d98c39";

    function bridge(command) {
        if (typeof pycmd === "function") {
            pycmd(command);
        } else {
            setTimeout(() => bridge(command), 50);
        }
    }

    function makeGradient(defs, id) {
        const gradient = document.createElementNS(svgNamespace, "linearGradient");
        gradient.id = id;
        gradient.setAttribute("x1", "0");
        gradient.setAttribute("x2", "0");
        gradient.setAttribute("y1", "1");
        gradient.setAttribute("y2", "0");
        for (let index = 0; index < 6; index += 1) {
            gradient.append(document.createElementNS(svgNamespace, "stop"));
        }
        defs.append(gradient);
        return gradient;
    }

    function setStops(gradient, baseline, introductions, followUps, nativeColor) {
        const total = baseline + introductions + followUps;
        const first = baseline / total;
        const second = (baseline + introductions) / total;
        const offsets = [0, first, first, second, second, 1];
        const colors = [nativeColor, nativeColor, introductionColor, introductionColor, followUpColor, followUpColor];
        for (let i = 0; i < offsets.length; i += 1) {
            gradient.children[i].setAttribute("offset", offsets[i]);
            gradient.children[i].setAttribute("stop-color", colors[i]);
        }
    }

    function onlyShowFutureDue(card, container) {
        for (const sibling of container.parentElement.children) {
            if (sibling !== container) sibling.hidden = true;
        }
        for (const sibling of container.children) {
            if (sibling !== card) sibling.hidden = true;
        }
        const style = document.createElement("style");
        style.textContent = `
            body { margin: 0; overflow: hidden; }
            .graphs-container {
                display: block !important;
                position: relative;
                width: 100% !important;
                margin: 0 !important;
            }
            [hidden] { display: none !important; }
            [data-forecast-chart] {
                display: flex !important;
                flex-direction: column;
                box-sizing: border-box;
                max-width: none !important;
                height: 100vh;
                position: relative;
            }
            [data-forecast-preview] {
                position: absolute;
                inset: 0;
                visibility: visible;
                pointer-events: none;
            }
            [data-forecast-chart] .graph {
                min-height: 0;
                flex: 1 1 0 !important;
            }
            [data-forecast-chart] .graph > :not(svg) { display: none !important; }
            [data-forecast-chart] svg { display: block; width: 100%; height: 100%; }
            [data-forecast-chart] svg:focus-visible { outline: 2px solid currentColor; }
            .tooltip { display: none !important; }
            .forecast-detail {
                position: absolute;
                z-index: 1;
                max-width: calc(100% - 16px);
                padding: 6px 10px;
                border: 1px solid currentColor;
                border-radius: 4px;
                background: Canvas;
                color: CanvasText;
                white-space: pre-line;
                pointer-events: none;
            }
            [data-forecast-chart] rect[data-forecast-extra] { visibility: hidden; }
            [data-forecast-chart] .cumulative-overlay,
            [data-forecast-chart] .y2-ticks { display: none !important; }
            .forecast-legend {
                display: flex;
                flex-wrap: wrap;
                justify-content: center;
                gap: 2px 1em;
                flex: 0 0 auto;
                margin-block: 4px;
            }
            .forecast-trends { pointer-events: none; }
            .forecast-trends line { stroke: CanvasText; stroke-width: 2.5; }
            [data-forecast-trend="baseline"] { stroke-dasharray: 5 4; }
            .forecast-trends [data-forecast-trend="total"] { stroke: #aa49a6; }
            .forecast-trend-baseline { color: CanvasText; }
            .forecast-trend-total .forecast-trend-swatch { color: #aa49a6; }
            .forecast-trend-swatch {
                display: inline-block;
                vertical-align: 0.2em;
                width: 1.15em;
                margin-inline-end: 0.35em;
                border-top: 2px solid;
            }
            .forecast-trend-baseline:not(.forecast-trend-combined) .forecast-trend-swatch {
                border-top-style: dashed;
            }
        `;
        document.head.append(style);

        const legend = document.createElement("div");
        legend.className = "forecast-legend";
        const labels = [
            ["Previously studied", "var(--forecast-native-fill, currentColor)"],
            ["Introductions", introductionColor],
            ["Follow-ups", followUpColor],
        ];
        for (const [label, color] of labels) {
            const entry = document.createElement("span");
            const swatch = document.createElement("span");
            swatch.style.color = color;
            swatch.textContent = "■ ";
            swatch.setAttribute("aria-hidden", "true");
            entry.append(swatch, label);
            legend.append(entry);
        }
        function trendKey(name) {
            const entry = document.createElement("span");
            entry.className = `forecast-trend-${name}`;
            const swatch = document.createElement("span");
            swatch.className = "forecast-trend-swatch";
            swatch.setAttribute("aria-hidden", "true");
            const label = document.createElement("span");
            entry.append(swatch, label);
            legend.append(entry);
            return entry;
        }
        const baselineTrend = trendKey("baseline");
        const totalTrend = trendKey("total");
        const axisNote = document.createElement("span");
        legend.append(axisNote);
        card.append(legend);
        card.dataset.forecastChart = "";
        return [legend, baselineTrend, totalTrend, axisNote];
    }

    function setup() {
        const heading = Array.from(document.querySelectorAll(".graphs-container h1"))
            .find(element => element.textContent.trim() === nativeTitle.trim());
        const card = heading?.closest(".graphs-container > *");
        const svg = card?.querySelector("svg:has(g.bars)");
        const bars = svg?.querySelector("g.bars");
        const hoverColumns = svg?.querySelector("g.hover-columns");
        // GraphRange.AllTime in the pinned bundled Future Due component.
        const all = card?.querySelector('input[type="radio"][value="3"]');
        const search = document.getElementById("statisticsSearchText");
        if (!bars || !hoverColumns || !all || !search) return;

        mountObserver.disconnect();
        heading.textContent = title;
        card.inert = true;
        const [legend, baselineTrend, totalTrend, axisNote] = onlyShowFutureDue(card, card.parentElement);
        const defs = document.createElementNS(svgNamespace, "defs");
        svg.prepend(defs);
        const trends = document.createElementNS(svgNamespace, "g");
        trends.classList.add("forecast-trends");
        trends.setAttribute("aria-hidden", "true");
        svg.append(trends);
        const numberFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 3 });
        const coefficientFormat = new Intl.NumberFormat(undefined, {
            maximumSignificantDigits: 3, useGrouping: false,
        });
        let pending = false;
        let ready = false;
        let previousAnchor;
        let buckets = makeBuckets();
        let deadline = performance.now() + renderTimeoutMs;
        updateLegend();

        function makeBuckets() {
            const result = [];
            let runningTotal = 0;
            for (let start = 0; start < days.length; start += bucketWidth) {
                const counts = [0, 0, 0];
                for (const day of days.slice(start, start + bucketWidth)) {
                    day.forEach((count, index) => counts[index] += count);
                }
                const total = counts.reduce((sum, count) => sum + count, 0);
                runningTotal += total;
                const withoutNew = zeroNew.slice(start, start + bucketWidth)
                    .reduce((sum, count) => sum + count, 0);
                result.push({ counts, total, runningTotal, withoutNew });
            }
            return result;
        }

        function updateLegend() {
            const [baseline, total] = fits;
            const coincide = baseline.every((value, index) => value === total[index]);
            function equation([slope, intercept]) {
                const sign = intercept < 0 ? "-" : "+";
                // The rendered fit uses native days. Convert its slope before rounding.
                const groupSlope = coefficientFormat.format(slope * bucketWidth);
                return `${groupSlope}x ${sign} ${coefficientFormat.format(Math.abs(intercept))}`;
            }
            const baselineLabel = coincide ? "No-new and total trend · N(x) = T(x)" : "No-new trend · N(x)";
            baselineTrend.lastChild.textContent = `${baselineLabel} = ${equation(baseline)}`;
            totalTrend.lastChild.textContent = `Scenario total trend · T(x) = ${equation(total)}`;
            baselineTrend.classList.toggle("forecast-trend-combined", coincide);
            totalTrend.hidden = coincide;
            const span = bucketWidth === 1 ? "1 study day" : `${bucketWidth} study days`;
            const workload = bucketWidth === 1 ? "Cards per study day" : "Daily averages in cards per study day";
            axisNote.textContent = `Each x step spans ${span} · ${workload}`;
            svg.setAttribute("aria-label", "Predicted Daily Load. "
                + `Horizontal axis: bar spans from today. Each step spans ${span}. Vertical axis: ${workload.toLowerCase()}. `
                + "Use Left and Right arrow keys to inspect bars.");
        }

        function drawTrends(anchor, firstBar) {
            // The sentinel's height rises from the native zero line. Its
            // known count makes its geometry a reference for cards per day.
            const height = Number(anchor.getAttribute("height"));
            const zero = Number(anchor.getAttribute("y")) + height;
            const unit = height * bucketWidth / scaleAnchor;
            const left = Number(firstBar.getAttribute("x"));
            const right = Number(anchor.getAttribute("x"));
            const day = (right - left) / days.length;
            const firstCenter = bucketWidth / 2;
            const lastCenter = days.length - firstCenter;
            const first = left + day * firstCenter;
            const last = left + day * lastCenter;
            const [baseline, total] = fits;
            const namedFits = totalTrend.hidden ? [["combined", baseline]] : [["total", total], ["baseline", baseline]];
            trends.replaceChildren();
            for (const [name, [slope, intercept]] of namedFits) {
                const start = slope * firstCenter + intercept;
                const end = slope * lastCenter + intercept;
                // Intersect the fitted segment with zero to preserve its slope.
                const x1 = start < 0 ? first + (last - first) * (-start / (end - start)) : first;
                const x2 = end < 0 ? first + (last - first) * (start / (start - end)) : last;
                const line = document.createElementNS(svgNamespace, "line");
                line.dataset.forecastTrend = name;
                line.setAttribute("x1", x1);
                line.setAttribute("x2", x2);
                line.setAttribute("y1", zero - unit * Math.max(0, start));
                line.setAttribute("y2", zero - unit * Math.max(0, end));
                trends.append(line);
            }
        }

        function drawForecast() {
            pending = false;
            const columns = hoverColumns.children;
            const anchorBinding = columns[columns.length - 1]?.__data__?.[0];
            // A render following a fetch can have the same daily totals as
            // the previous one. Require the new native binding before presenting it.
            const horizon = days.length;
            if (columns.length !== buckets.length + 1 || !anchorBinding || anchorBinding === previousAnchor
                || anchorBinding.x0 !== horizon || anchorBinding.x1 !== horizon
                || anchorBinding[0]?.[1] !== scaleAnchor
                || svg.__transition
                || [...svg.querySelectorAll("*")].some(element => element.__transition)) {
                if (ready || performance.now() < deadline) queueDraw();
                return;
            }

            let anchor;
            let mapped = 0;
            for (const bar of bars.children) {
                const bin = bar.__data__;
                const start = bin?.x0;
                const bucket = buckets[start / bucketWidth];
                const isAnchor = bin === anchorBinding;
                if (isAnchor) anchor = bar;
                const nativeColor = bar.getAttribute("fill");
                const matching = bucket && bin.x1 === start + bucketWidth
                    && bin.reduce((sum, [, count]) => sum + count, 0) === bucket.total && nativeColor;
                bar.toggleAttribute("data-forecast-extra", !matching);
                if (!matching) {
                    delete bar.dataset.forecastDay;
                    continue;
                }
                bar.dataset.forecastDay = start + 1;
                bucket.bar = bar;
                mapped += 1;
                if (start === 0) legend.style.setProperty("--forecast-native-fill", nativeColor);
                const [existing, introductions, followUps] = bucket.counts;
                if (!introductions && !followUps) continue;
                const id = `forecast-tip-${start}`;
                const gradient = document.getElementById(id) ?? makeGradient(defs, id);
                setStops(gradient, existing, introductions, followUps, nativeColor);
                bar.style.fill = `url(#${id})`;
                bar.dataset.forecastGradient = id;
            }
            if (mapped !== buckets.length || !anchor || !Number(anchor.getAttribute("height"))) {
                if (!ready && performance.now() < deadline) queueDraw();
                return;
            }

            // Native x positions count days and native heights use summed counts.
            // Equal-width bins let the labels show groups and daily averages.
            for (const tick of svg.querySelectorAll(".x-ticks .tick, .y-ticks .tick")) {
                tick.querySelector("text").textContent = numberFormat.format(tick.__data__ / bucketWidth);
            }
            drawTrends(anchor, buckets[0].bar);
            if (ready) return;
            ready = true;
            document.documentElement.dataset.forecastReady = generation;
            bridge(`forecast-ready:${generation}`);
        }

        function queueDraw() {
            if (!pending) {
                pending = true;
                requestAnimationFrame(drawForecast);
            }
        }

        // Observe native transitions on resize and re-render without observing
        // the added gradients, labels, or trend nodes.
        new MutationObserver(queueDraw).observe(bars, {
            subtree: true, childList: true, attributes: true,
            attributeFilter: ["fill", "x", "y", "height", "width"],
        });
        const detail = document.createElement("div");
        detail.className = "forecast-detail";
        detail.setAttribute("role", "status");
        detail.hidden = true;
        card.append(detail);

        const dateFormat = new Intl.DateTimeFormat(undefined, {
            weekday: "short", month: "short", day: "numeric", timeZone: "UTC",
        });
        let pointedDay;
        function clearDetail() {
            pointedDay = undefined;
            detail.hidden = true;
        }

        function dateAt(day) {
            const date = new Date(`${firstDate}T00:00:00Z`);
            date.setUTCDate(date.getUTCDate() + day);
            return date;
        }

        function showDetail(index) {
            if (!document.documentElement.hasAttribute("data-forecast-presented")) return;
            const bucket = buckets[index];
            if (!bucket) {
                clearDetail();
                return;
            }
            if (pointedDay === index) return;

            const start = index * bucketWidth;
            const from = dateAt(start);
            const label = bucketWidth === 1 ? dateFormat.format(from)
                : dateFormat.formatRange(from, dateAt(start + bucketWidth - 1));
            const average = count => numberFormat.format(count / bucketWidth);
            const [existing, introductions, followUps] = bucket.counts.map(average);
            const unit = bucketWidth === 1 ? "" : " per study day";
            detail.textContent = `${index === 0 ? "Today · " : ""}${label}\n`
                + `${existing} previously studied · ${introductions} introductions · ${followUps} follow-ups · ${average(bucket.total)} total${unit}\n`
                + `Without new cards: ${average(bucket.withoutNew)}${unit} · Running total: ${bucket.runningTotal}`;
            detail.hidden = false;
            pointedDay = index;

            const chart = card.getBoundingClientRect();
            const target = bucket.bar.getBoundingClientRect();
            const right = chart.width - detail.offsetWidth - 8;
            const bottom = chart.height - detail.offsetHeight - 8;
            const left = Math.max(8, Math.min(target.right - chart.left + 8, right));
            const belowHeading = heading.getBoundingClientRect().bottom - chart.top + 8;
            const top = Math.max(belowHeading, Math.min(target.top - chart.top - detail.offsetHeight - 6, bottom));
            detail.style.left = `${left}px`;
            detail.style.top = `${top}px`;
        }

        svg.addEventListener("pointerleave", clearDetail);
        svg.addEventListener("pointermove", event => {
            const hover = event.target.closest("g.hover-columns rect");
            const rect = event.target.closest("g.bars rect");
            const day = hover?.__data__?.[0]?.x0 ?? rect?.__data__?.x0;
            showDetail(day / bucketWidth);
        });
        svg.setAttribute("tabindex", "0");
        svg.addEventListener("focus", () => showDetail(pointedDay ?? 0));
        svg.addEventListener("blur", clearDetail);
        svg.addEventListener("keydown", event => {
            const current = pointedDay ?? 0;
            const offsets = { ArrowLeft: -1, ArrowRight: 1, Home: -buckets.length, End: buckets.length };
            if (!Object.hasOwn(offsets, event.key)) return;
            event.preventDefault();
            showDetail(Math.max(0, Math.min(current + offsets[event.key], buckets.length - 1)));
        });
        let preview;
        let presenting;
        const page = document.documentElement.dataset;
        window.deferForecast = keepPrevious => {
            clearDetail();
            if (keepPrevious && Object.hasOwn(page, "forecastPresented")) {
                // Capture the settled DOM, including legend and gradients, so the
                // native histogram can render independently behind the preview.
                preview = card.cloneNode(true);
                preview.dataset.forecastPreview = "";
                preview.inert = true;
                const copy = preview.querySelector("svg");
                const { width, height } = svg.getBoundingClientRect();
                if (!copy.hasAttribute("viewBox")) copy.setAttribute("viewBox", `0 0 ${width} ${height}`);
                for (const gradient of copy.querySelectorAll("defs linearGradient[id]")) {
                    gradient.id = `preview-${gradient.id}`;
                }
                for (const bar of copy.querySelectorAll("rect[data-forecast-gradient]")) {
                    bar.style.fill = `url(#preview-${bar.dataset.forecastGradient})`;
                }
                card.after(preview);
            } else if (!keepPrevious) {
                preview?.remove();
                preview = undefined;
            }
            presenting = undefined;
            card.inert = true;
            delete page.forecastVisible;
            delete page.forecastPresented;
        };
        window.presentForecast = (requestGeneration, request) => {
            if (Number(page.forecastReady) !== requestGeneration) return;
            preview?.remove();
            preview = undefined;
            presenting = request;
            page.forecastVisible = "";
            requestAnimationFrame(() => requestAnimationFrame(() => {
                if (presenting === request) bridge(`forecast-presented:${request}`);
            }));
        };
        window.activateForecast = request => {
            if (presenting === request) {
                page.forecastPresented = "";
                card.inert = false;
            }
        };
        window.updateForecast = payload => {
            previousAnchor = hoverColumns.lastElementChild?.__data__?.[0];
            ({ days, zeroNew, firstDate, generation, graphs, trends: fits, bucketWidth, scaleAnchor } = payload);
            buckets = makeBuckets();
            updateLegend();
            ready = false;
            deadline = performance.now() + renderTimeoutMs;
            clearDetail();
            delete document.documentElement.dataset.forecastReady;
            defs.replaceChildren();
            for (const bar of bars.children) {
                bar.style.removeProperty("fill");
                delete bar.dataset.forecastGradient;
            }
            // The hidden native Stats controller bound these events to its
            // Svelte search store. No such search reaches the collection.
            search.value = `forecast-${generation}`;
            search.dispatchEvent(new Event("input", { bubbles: true }));
            search.dispatchEvent(new Event("change", { bubbles: true }));
            queueDraw();
        };
        all.click();
        queueDraw();
    }

    const mountObserver = new MutationObserver(setup);
    mountObserver.observe(document, { childList: true, subtree: true });
})();
