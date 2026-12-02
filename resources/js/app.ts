import { createInertiaApp, type ResolvedComponent } from '@inertiajs/svelte';
import './gate.css';

const pages = import.meta.glob<ResolvedComponent>(
  './pages/*.svelte',
  { eager: true },
);

void createInertiaApp({
  title: (title) => title ? `${title} | Gate` : 'Gate',
  resolve(name) {
    const page = pages[`./pages/${name}.svelte`];
    if (!page) {
      throw new Error(`Página não encontrada: ${name}`);
    }
    return page;
  },
});
