/* Bind report dates and counts to the bundled Stats histogram's native bars. */
(() => {
    if (location.pathname !== "/graphs") return;

    const { buckets, generation, graphs, nativeTitle, preferences } = histogramPayload;
    installHistogramRequests(() => graphs, preferences);

    function setup() {
        const histogram = findFutureDue(nativeTitle);
        if (!histogram) return;
        mountObserver.disconnect();
        const { heading, card, svg, bars, hoverColumns, all } = histogram;
        isolateHistogram(card, card.parentElement);
        card.id = "admitted-chart";
        heading.textContent = "New Cards Admitted Over Time";
        const style = document.createElement("style");
        style.textContent = `
            body { margin: 0; overflow: hidden; }
            .graphs-container { display: block !important; width: 100% !important; margin: 0 !important; }
            [hidden], .tooltip { display: none !important; }
            #admitted-chart {
                display: flex !important;
                flex-direction: column;
                box-sizing: border-box;
                max-width: none !important;
                height: 100vh;
                position: relative;
            }
            #admitted-chart .graph { min-height: 0; flex: 1 1 0 !important; }
            #admitted-chart .graph > :not(svg),
            #admitted-chart .cumulative-overlay, #admitted-chart .y2-ticks {
                display: none !important;
            }
            #admitted-chart svg { display: block; width: 100%; height: 100%; }
            #admitted-chart svg:focus-visible { outline: 2px solid currentColor; }
            #admitted-chart rect[data-admitted-extra] { visibility: hidden; }
            .admitted-detail {
                position: absolute;
                z-index: 1;
                inset-inline-start: 12px;
                top: 44px;
                padding: 6px 10px;
                border: 1px solid currentColor;
                border-radius: 4px;
                background: Canvas;
                color: CanvasText;
                white-space: pre-line;
                pointer-events: none;
            }
        `;
        document.head.append(style);

        const detail = document.createElement("div");
        detail.className = "admitted-detail";
        detail.setAttribute("role", "status");
        detail.hidden = true;
        card.append(detail);

        let activeIndex;
        const formatCount = new Intl.NumberFormat();
        const formatDate = new Intl.DateTimeFormat(undefined, {
            month: "short", day: "numeric", timeZone: "UTC",
        });
        function showDetail(index) {
            activeIndex = buckets[index] ? index : undefined;
            detail.hidden = activeIndex === undefined;
            if (detail.hidden) return;
            const [start, end, count] = buckets[index];
            const date = start === end ? start : `${start} to ${end}`;
            detail.textContent = `${date}\n${formatCount.format(count)} ${count === 1 ? "card" : "cards"} admitted`;
        }

        let presented = false;
        let scheduled = false;
        function describe(rect, bin) {
            const bucket = buckets[bin?.x0];
            rect.toggleAttribute("data-admitted-extra", !bucket);
            if (bucket) {
                [rect.dataset.admittedStart, rect.dataset.admittedEnd] = bucket;
            } else {
                delete rect.dataset.admittedStart;
                delete rect.dataset.admittedEnd;
            }
            return bucket && bin.x1 === bin.x0 + 1
                && bin.reduce((count, [, value]) => count + value, 0) === bucket[2];
        }

        function annotate() {
            scheduled = false;
            const columns = [...hoverColumns.children];
            const anchor = columns.at(-1)?.__data__?.[0];
            if (columns.length !== buckets.length + 1 || anchor?.x0 !== buckets.length
                || anchor.x1 !== buckets.length) return;
            const nativeBars = [...bars.children];
            if (nativeBars.length !== columns.length) return;
            if (svg.__transition || [...svg.querySelectorAll("*")].some(node => node.__transition)
                || nativeBars.some(rect => !rect.getAttribute("fill"))) {
                queueAnnotation();
                return;
            }

            const barMatches = nativeBars.map(rect => describe(rect, rect.__data__));
            const columnMatches = columns.map(rect => describe(rect, rect.__data__?.[0]));
            if (!barMatches.slice(0, -1).every(Boolean)
                || !columnMatches.slice(0, -1).every(Boolean)) return;
            for (const tick of svg.querySelectorAll(".x-ticks .tick")) {
                const date = buckets[tick.__data__]?.[0] ?? buckets.at(-1)[1];
                const label = tick.querySelector("text");
                const formatted = formatDate.format(new Date(`${date}T00:00:00Z`));
                if (label.textContent !== formatted) label.textContent = formatted;
            }
            if (!presented) {
                presented = true;
                // Let the annotated histogram paint before the Qt cover is removed.
                requestAnimationFrame(() => requestAnimationFrame(() => {
                    card.dataset.admittedReady = "";
                    histogramBridge(`admitted-ready:${generation}`);
                }));
            }
        }

        function queueAnnotation() {
            if (!scheduled) {
                scheduled = true;
                requestAnimationFrame(annotate);
            }
        }

        const observer = new MutationObserver(queueAnnotation);
        observer.observe(svg, {
            subtree: true, childList: true, attributes: true,
            attributeFilter: ["fill", "x", "y", "height", "width"],
        });
        svg.addEventListener("pointerleave", () => showDetail());
        svg.addEventListener("pointermove", event => {
            const column = event.target.closest("g.hover-columns rect");
            const bar = event.target.closest("g.bars rect");
            showDetail(column?.__data__?.[0]?.x0 ?? bar?.__data__?.x0);
        });
        svg.setAttribute("tabindex", "0");
        svg.setAttribute("aria-label", `${heading.textContent}. Use the left and right arrow keys to inspect counts by study date.`);
        svg.addEventListener("focus", () => showDetail(0));
        svg.addEventListener("blur", () => showDetail());
        svg.addEventListener("keydown", event => {
            const offsets = { ArrowLeft: -1, ArrowRight: 1, Home: -buckets.length, End: buckets.length };
            if (!Object.hasOwn(offsets, event.key)) return;
            event.preventDefault();
            showDetail(Math.max(0, Math.min((activeIndex ?? 0) + offsets[event.key], buckets.length - 1)));
        });
        all.click();
        queueAnnotation();
    }

    const mountObserver = new MutationObserver(setup);
    mountObserver.observe(document, { childList: true, subtree: true });
})();
