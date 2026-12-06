import {useEffect, useRef} from 'react';

const revealTargets = [
  '.message', '.welcome-screen', '.trip-choice-card', '.query-card', '.conflict-card',
  '.intent-trace', '.feature-heading', '.dashboard-metrics > div', '.dashboard-hero',
  '.roadbook-card', '.platform-card', '.experience-library', '.experience-record',
  '.kb-card', '.kb-test', '.kb-summary', '.settings-section', '.tool-card',
].join(',');

export default function useWorkspaceMotion(page, reducedMotion) {
  const root = useRef(null);

  useEffect(() => {
    const element = root.current;
    if (!element) return;
    const media = matchMedia('(prefers-reduced-motion: reduce)');
    let observer;
    let mutations;
    let transition;
    let frame;
    const pending = new Set();
    const seen = new WeakSet();

    function stop() {
      observer?.disconnect();
      mutations?.disconnect();
      transition?.cancel();
      cancelAnimationFrame(frame);
      for (const node of pending) node.classList.remove('workspace-enter');
      pending.clear();
    }

    function start() {
      stop();
      if (reducedMotion || media.matches) return;
      observer = new IntersectionObserver(entries => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          entry.target.classList.add('workspace-visible');
          pending.delete(entry.target);
          observer.unobserve(entry.target);
        }
      }, {threshold: 0.04});

      function observe(node) {
        if (seen.has(node)) return;
        seen.add(node);
        node.classList.add('workspace-enter');
        pending.add(node);
        observer.observe(node);
      }

      function discover(nodes) {
        for (const node of nodes) {
          if (!(node instanceof Element)) continue;
          if (node.matches(revealTargets)) observe(node);
          node.querySelectorAll(revealTargets).forEach(observe);
        }
      }

      discover([element]);
      mutations = new MutationObserver(records => {
        discover(records.flatMap(record => [...record.addedNodes]));
      });
      mutations.observe(element, {childList: true, subtree: true});
      frame = requestAnimationFrame(() => {
        const content = element.querySelector('.main-shell > .feature-page, .main-shell > .chat-workspace');
        if (content) {
          transition = content.animate([
            {opacity: 0.55, transform: 'translateY(7px)'},
            {opacity: 1, transform: 'translateY(0)'},
          ], {duration: 360, easing: 'cubic-bezier(.22,1,.36,1)'});
        }
      });
    }

    start();
    media.addEventListener('change', start);
    return () => {
      stop();
      media.removeEventListener('change', start);
    };
  }, [page, reducedMotion]);

  return root;
}
