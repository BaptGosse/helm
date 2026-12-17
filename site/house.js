// The ghost light and the tickets. The same file is in BaptGosse/linux-packages and BaptGosse/helm.
(() => {
	const root = document.documentElement;
	const dark = matchMedia('(prefers-color-scheme: dark)');
	const still = matchMedia('(prefers-reduced-motion: reduce)');
	const status = document.querySelector('[role="status"]');
	const light = document.querySelector('.ghost-light');

	const stored = () => {
		try {
			return localStorage.getItem('theme');
		} catch {
			return null;
		}
	};
	const apply = (theme) => {
		root.dataset.theme = theme;
		light.setAttribute('aria-pressed', theme === 'dark');
	};

	light.setAttribute('aria-pressed', root.dataset.theme === 'dark');
	dark.addEventListener('change', () => {
		if (!stored()) apply(dark.matches ? 'dark' : 'light');
	});
	light.addEventListener('click', () => {
		const next = root.dataset.theme === 'dark' ? 'light' : 'dark';
		try {
			localStorage.setItem('theme', next);
		} catch {}
		if (still.matches || !document.startViewTransition) return apply(next);
		const box = light.getBoundingClientRect();
		const x = box.left + box.width / 2;
		const y = box.top + box.height / 3;
		const reach = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
		root.classList.add('theme-change');
		const change = document.startViewTransition(() => apply(next));
		change.finished.finally(() => root.classList.remove('theme-change'));
		change.ready.then(() =>
			root.animate(
				{ clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${reach}px at ${x}px ${y}px)`] },
				{ duration: 550, easing: 'cubic-bezier(0.4, 0, 0.2, 1)', pseudoElement: '::view-transition-new(root)' }
			)
		);
	});

	// Each word of a command stays whole, and a long address is cut after a slash
	for (const code of document.querySelectorAll('.ticket code')) {
		for (const text of [...code.childNodes]) {
			if (text.nodeType !== Node.TEXT_NODE) continue;
			const parts = text.data.split(/([^\s=]+=?)/);
			text.replaceWith(...parts.map((part, index) => {
				if (index % 2 === 0) return part;
				const word = document.createElement('span');
				for (const piece of part.split(/(?<=[^:/]\/)/)) word.append(piece, document.createElement('wbr'));
				return word;
			}));
		}
	}

	const select = (element) => {
		const range = document.createRange();
		range.selectNodeContents(element);
		const selection = getSelection();
		selection.removeAllRanges();
		selection.addRange(range);
	};
	const copy = async (code) => {
		try {
			await navigator.clipboard.writeText(code.textContent.trim());
			return true;
		} catch {
			select(code);
			return document.execCommand('copy');
		}
	};
	const clocks = new WeakMap();
	document.addEventListener('click', async (event) => {
		const stub = event.target.closest('.stub');
		if (!stub) return;
		const label = (stub.dataset.label ??= stub.textContent);
		const done = await copy(stub.parentNode.querySelector('code'));
		stub.dataset.state = done ? 'copied' : 'selected';
		stub.textContent = done ? stub.dataset.copied : 'Ctrl + C';
		status.textContent = stub.textContent;
		clearTimeout(clocks.get(stub));
		clocks.set(stub, setTimeout(() => {
			delete stub.dataset.state;
			stub.textContent = label;
			status.textContent = '';
		}, 1800));
	});
})();
