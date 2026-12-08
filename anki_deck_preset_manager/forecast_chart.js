/*
 * Adapter for the bundled Anki Desktop 26.09.5 Stats route.
 * Native FutureDue.svelte, HistogramGraph.svelte and histogram-graph.ts
 * retain the bars, axes, events, colors, and sizing. Only this page receives
 * projected counts and a vertical fill on bars with additional workload.
 */
(() => {
    if (location.pathname !== "/graphs") return;

    let { days, firstDate, generation, graphs } = forecastPayload;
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
        loadingStyle.textContent = "html:not([data-forecast-presented]) body { visibility: hidden; }";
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
            .graphs-container { display: block !important; width: 100% !important; margin: 0 !important; }
            [hidden] { display: none !important; }
            [data-forecast-chart] {
                display: flex !important;
                flex-direction: column;
                box-sizing: border-box;
                max-width: none !important;
                height: 100vh;
                position: relative;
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
            .forecast-legend { text-align: center; flex: 0 0 auto; margin-block: 4px; }
            .forecast-legend span + span { margin-inline-start: 1em; }
        `;
        document.head.append(style);

        const legend = document.createElement("div");
        legend.className = "forecast-legend";
        const labels = [
            ["Baseline", "var(--forecast-native-fill, currentColor)"],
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
        card.append(legend);
        card.dataset.forecastChart = "";
        return legend;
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
        const legend = onlyShowFutureDue(card, card.parentElement);
        const defs = document.createElementNS(svgNamespace, "defs");
        svg.prepend(defs);
        let pending = false;
        let ready = false;
        let deadline = performance.now() + renderTimeoutMs;

        function colorBars() {
            pending = false;
            let mapped = 0;
            for (const bar of bars.children) {
                // Use the native D3 binding, including its original day boundaries.
                const bin = bar.__data__;
                const index = bin?.x0;
                const counts = days[index];
                const matching = counts && bin.x1 === index + 1
                    && bin.some(([day, total]) => day === index && total === counts[0] + counts[1] + counts[2]);
                bar.toggleAttribute("data-forecast-extra", !matching);
                if (!matching) {
                    delete bar.dataset.forecastDay;
                    continue;
                }

                const nativeColor = bar.getAttribute("fill");
                if (!nativeColor) continue;
                bar.dataset.forecastDay = index + 1;
                mapped += 1;
                if (index === 0) legend.style.setProperty("--forecast-native-fill", nativeColor);
                const [baseline, introductions, followUps] = counts;
                if (!introductions && !followUps) continue;
                const id = `forecast-tip-${index}`;
                const gradient = document.getElementById(id) ?? makeGradient(defs, id);
                setStops(gradient, baseline, introductions, followUps, nativeColor);
                bar.style.fill = `url(#${id})`;
                bar.dataset.forecastGradient = id;
            }
            if (ready || performance.now() >= deadline) return;
            // Native bars may retain zero-height exit nodes. The live hover columns track
            // the chart's current domain, even when old and new ranges share the same totals.
            const dayEnds = Array.from(hoverColumns.children, column => column.__data__?.[0]?.x1 ?? 0);
            const rightBoundary = Math.max(0, ...dayEnds);
            // A D3 data rebind may not trigger the mutation observer. Check through the transition.
            if (mapped !== days.length || rightBoundary !== days.length
                || svg.__transition || [...svg.querySelectorAll("*")].some(element => element.__transition)) {
                queueColoring();
                return;
            }
            ready = true;
            document.documentElement.dataset.forecastReady = generation;
            bridge(`forecast-ready:${generation}`);
        }

        function queueColoring() {
            if (!pending) {
                pending = true;
                requestAnimationFrame(colorBars);
            }
        }

        // Native redraws keep responsibility for bar geometry and fill, including
        // range transitions, theme changes and resizing.
        new MutationObserver(queueColoring).observe(bars, {
            subtree: true, childList: true, attributes: true, attributeFilter: ["fill"],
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

        function showDetail(index) {
            if (!document.documentElement.hasAttribute("data-forecast-presented")) return;
            if (!Number.isInteger(index) || index < 0 || index >= days.length) {
                clearDetail();
                return;
            }
            if (pointedDay === index) return;
            const bar = bars.querySelector(`[data-forecast-day="${index + 1}"]`);
            if (!bar) return;

            const date = new Date(`${firstDate}T00:00:00Z`);
            date.setUTCDate(date.getUTCDate() + index);
            const label = dateFormat.format(date);
            const [baseline, introductions, followUps] = days[index];
            const total = baseline + introductions + followUps;
            const runningTotal = days.slice(0, index + 1).reduce(
                (sum, [base, first, follow]) => sum + base + first + follow, 0,
            );
            detail.textContent = `${index === 0 ? "Today · " : ""}${label}\n`
                + `${baseline} baseline · ${introductions} introductions · ${followUps} follow-ups · ${total} total\n`
                + `Running total: ${runningTotal}`;
            detail.hidden = false;
            pointedDay = index;

            const chart = card.getBoundingClientRect();
            const target = bar.getBoundingClientRect();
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
            showDetail(hover?.__data__?.[0]?.x0 ?? rect?.__data__?.x0);
        });
        svg.setAttribute("tabindex", "0");
        svg.setAttribute("aria-label", "Predicted Daily Load. Use Left and Right arrow keys to inspect study days.");
        svg.addEventListener("focus", () => showDetail(pointedDay ?? 0));
        svg.addEventListener("blur", clearDetail);
        svg.addEventListener("keydown", event => {
            const current = pointedDay ?? 0;
            const offsets = { ArrowLeft: -1, ArrowRight: 1, Home: -days.length, End: days.length };
            if (!Object.hasOwn(offsets, event.key)) return;
            event.preventDefault();
            showDetail(Math.max(0, Math.min(current + offsets[event.key], days.length - 1)));
        });
        window.clearForecastDetail = clearDetail;
        window.updateForecast = payload => {
            ({ days, firstDate, generation, graphs } = payload);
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
            queueColoring();
        };
        all.click();
        queueColoring();
    }

    const mountObserver = new MutationObserver(setup);
    mountObserver.observe(document, { childList: true, subtree: true });
})();
