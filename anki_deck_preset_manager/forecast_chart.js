/*
 * Adapter for the bundled Anki Desktop 26.09.5 Stats route.
 * Native FutureDue.svelte, HistogramGraph.svelte and histogram-graph.ts
 * retain the bars, axes, events, colors, and sizing. Only this page receives
 * projected counts and a vertical fill on bars with additional workload.
 */
(() => {
    if (location.pathname !== "/graphs") return;

    const { days, generation, responses, title } = forecastPayload;
    const fetchNative = window.fetch.bind(window);
    window.fetch = (input, options) => {
        const url = new URL(input instanceof Request ? input.url : input, location.href);
        const method = options?.method ?? (input instanceof Request ? input.method : "GET");
        if (method === "POST" && url.origin === location.origin && Object.hasOwn(responses, url.pathname)) {
            const bytes = Uint8Array.from(atob(responses[url.pathname]), char => char.charCodeAt(0));
            return Promise.resolve(new Response(bytes, {
                headers: { "Content-Type": "application/binary" }
            }));
        }
        return fetchNative(input, options);
    };

    document.addEventListener("DOMContentLoaded", () => {
        const loadingStyle = document.createElement("style");
        loadingStyle.textContent = "html:not([data-forecast-ready]) body { visibility: hidden; }";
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
            [data-forecast-chart] { max-width: none !important; }
            [data-forecast-chart] .graph > :not(svg) { display: none !important; }
            [data-forecast-chart] svg { display: block; width: 100%; max-height: calc(100vh - 63px); }
            [data-forecast-chart] rect[data-forecast-extra] { visibility: hidden; }
            .forecast-legend { text-align: center; margin-bottom: 4px; }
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
            .find(element => element.textContent.trim() === title.trim());
        const card = heading?.closest(".graphs-container > *");
        const svg = card?.querySelector("svg:has(g.bars)");
        const bars = svg?.querySelector("g.bars");
        // GraphRange.AllTime in the pinned bundled Future Due component.
        const all = card?.querySelector('input[type="radio"][value="3"]');
        if (!bars || !all) return;

        mountObserver.disconnect();
        const legend = onlyShowFutureDue(card, card.parentElement);
        const defs = document.createElementNS(svgNamespace, "defs");
        svg.prepend(defs);
        let pending = false;
        let ready = false;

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
            if (mapped === days.length && !ready) {
                ready = true;
                document.documentElement.dataset.forecastReady = generation;
                bridge(`forecast-ready:${generation}`);
            }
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
        let pointedDay;
        svg.addEventListener("pointermove", event => {
            const hover = event.target.closest("g.hover-columns rect");
            const rect = event.target.closest("g.bars rect");
            const index = hover?.__data__?.[0]?.x0 ?? rect?.__data__?.x0;
            if (index !== pointedDay && Number.isInteger(index) && index >= 0 && index < days.length) {
                pointedDay = index;
                bridge(`forecast-day:${generation}:${index + 1}`);
            }
        });
        all.click();
        queueColoring();
    }

    const mountObserver = new MutationObserver(setup);
    mountObserver.observe(document, { childList: true, subtree: true });
})();
