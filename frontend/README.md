# Skill Forge dashboard

The web page for the live demo: React 19, TypeScript and Vite, without any UI library.

| Part of the page | File | What it does |
|---|---|---|
| Forge Runner | `src/components/ForgeRunner.tsx` | Starts a forge and shows every stage of the pipeline while it runs |
| Skill Registry | `src/components/SkillTable.tsx` | Lists the saved tools; approve, inspect or unload them |
| Code Inspector | `src/components/CodeInspector.tsx` | Shows the source code of one tool |

The logic is kept out of the components so that it can be tested without a browser:

- `src/sse.ts` reads the event stream that the backend sends during a forge
- `src/pipeline.ts` turns those events into what the page shows
- `src/api.ts` talks to the backend and puts errors into words

## Commands

```bash
npm install      # once
npm run dev      # http://localhost:5173, needs the backend on port 8000
npm test         # unit tests, needs Node 22.18 or newer
npm run lint
npm run build
```

In development, Vite forwards every `/api` request to the backend at `http://127.0.0.1:8000`
(see `vite.config.ts`). How to start the backend is described in the [main README](../README.md).
