/* Shared adapter for Anki Desktop 26.09.5's bundled Stats route. */

function installHistogramRequests(getGraphs, preferences) {
    const fetchNative = window.fetch.bind(window);
    window.fetch = (input, options) => {
        const url = new URL(input instanceof Request ? input.url : input, location.href);
        const method = options?.method ?? (input instanceof Request ? input.method : "GET");
        if (method !== "POST" || url.origin !== location.origin) return fetchNative(input, options);
        const replies = {
            "/_anki/graphs": getGraphs(),
            "/_anki/getGraphPreferences": preferences,
            "/_anki/setGraphPreferences": "",
        };
        if (!Object.hasOwn(replies, url.pathname)) {
            if (url.pathname !== "/_anki/i18nResources") return fetchNative(input, options);
            // i18n is the one shared application RPC the page actually needs.
            // An aborted chart startup must not open Anki's blocking alert.
            return fetchNative(input, options).catch(error => {
                if (error.name !== "TypeError") throw error;
                return fetchNative(input, options).catch(retryError => {
                    if (retryError.name !== "TypeError") throw retryError;
                    console.warn("Chart could not load Anki translations", retryError);
                    throw new DOMException("Chart translations unavailable", "AbortError");
                });
            });
        }
        const bytes = Uint8Array.from(atob(replies[url.pathname]), char => char.charCodeAt(0));
        return Promise.resolve(new Response(bytes, {
            headers: { "Content-Type": "application/binary" }
        }));
    };
}

function histogramBridge(command) {
    if (typeof pycmd === "function") {
        pycmd(command);
    } else {
        setTimeout(() => histogramBridge(command), 50);
    }
}

function isolateHistogram(card, container) {
    for (const sibling of container.parentElement.children) {
        if (sibling !== container) sibling.hidden = true;
    }
    for (const sibling of container.children) {
        if (sibling !== card) sibling.hidden = true;
    }
}

function findFutureDue(nativeTitle) {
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
    return { heading, card, svg, bars, hoverColumns, all, search };
}
