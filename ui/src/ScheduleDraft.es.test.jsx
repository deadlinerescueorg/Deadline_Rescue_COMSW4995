// @vitest-environment jsdom
/**
 * The plan actions in Spanish: making, approving and the "does not fit"
 * help. The API client is replaced so no request leaves the test.
 */
import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, requestJson } from "./api.js";
import { saveLanguagePreference } from "./i18n/language.js";
import ScheduleDraft from "./ScheduleDraft.jsx";

vi.mock("./api.js", async (importOriginal) => ({
  ...(await importOriginal()),
  api: vi.fn(),
  requestJson: vi.fn(),
}));

const tasks = [
  { id: "lab", title: "Informe de laboratorio", course: "QUIM 101" },
];

/** A feasible preview with one future one-hour session. */
const preview = {
  version_id: "v1",
  start_date: "2030-01-07",
  timezone: "America/New_York",
  explanation: "",
  excluded_task_ids: [],
  result: {
    status: "feasible",
    sessions: [
      {
        task_id: "lab",
        start: "2030-01-07T15:00:00Z",
        end: "2030-01-07T16:00:00Z",
      },
    ],
  },
};

/** Answer each endpoint with `answers[path]`, rejecting unknown ones. */
function answer(answers) {
  requestJson.mockImplementation(async (path) => {
    for (const [prefix, value] of Object.entries(answers)) {
      if (path.includes(prefix)) return value;
    }
    throw new Error("no answer");
  });
}

function show() {
  return render(
    <ScheduleDraft
      startDate="2030-01-07"
      timeZone="America/New_York"
      tasks={tasks}
      disabled={false}
      previousVersion={null}
      restoredPlan={null}
      onDraftVersion={() => {}}
    />,
  );
}

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("ScheduleDraft in Spanish", () => {
  it("makes, then approves a plan in Spanish", async () => {
    answer({ preview, "/approve": { version_id: "v1", approved_at: "now" } });
    show();
    expect(screen.queryByText("Make my plan")).toBeNull();
    await userEvent.click(
      screen.getByRole("button", { name: "Crear mi plan" }),
    );
    expect(
      await screen.findByText("Borrador listo. Revísalo y luego apruébalo."),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Crear un borrador nuevo" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: "Horario semanal" }),
    ).toBeTruthy();

    await userEvent.click(
      screen.getByRole("button", { name: "Aprobar este plan" }),
    );
    expect(
      await screen.findByText(
        "Plan aprobado: 1 hora en 1 día. Todas las entregas de estas dos semanas están cubiertas.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Descargar calendario (.ics)" }),
    ).toBeTruthy();
    expect(screen.queryByText(/Plan approved/)).toBeNull();
  });

  it("re-reads an open triage draft's explanation after a language switch", async () => {
    saveLanguagePreference("en");
    const draft = {
      version_id: "t1",
      start_date: "2030-01-07",
      timezone: "America/New_York",
      explanation: "Not everything fits.",
      result: {
        status: "triage",
        sessions: preview.result.sessions,
        shortfalls: [{ task_id: "lab", missing_minutes: 30 }],
      },
    };
    api.mockResolvedValue({
      plans: [
        { version: "other", explanation: "Otro plan." },
        { version: "t1", explanation: "No todo cabe." },
      ],
    });
    render(
      <ScheduleDraft
        startDate="2030-01-07"
        timeZone="America/New_York"
        tasks={tasks}
        disabled={false}
        previousVersion={null}
        restoredPlan={null}
        initialDraft={draft}
        onDraftVersion={() => {}}
      />,
    );
    expect(screen.getByText("Not everything fits.")).toBeTruthy();
    act(() => saveLanguagePreference("es"));
    expect(await screen.findByText("No todo cabe.")).toBeTruthy();
    expect(screen.queryByText("Not everything fits.")).toBeNull();
    expect(api).toHaveBeenCalledWith("/workspace");
  });

  it("re-reads a draft that arrives after the language was switched", async () => {
    saveLanguagePreference("en");
    let arrive;
    const late = new Promise((resolve) => (arrive = resolve));
    requestJson.mockImplementation(async () => late);
    api.mockResolvedValue({
      plans: [{ version: "t2", explanation: "No todo cabe." }],
    });
    show();
    await userEvent.click(screen.getByRole("button", { name: "Make my plan" }));
    // The student switches while the plan is still being made, then it lands
    // with the explanation written for the earlier language.
    act(() => saveLanguagePreference("es"));
    arrive({
      ...preview,
      version_id: "t2",
      explanation: "Not everything fits.",
      result: {
        ...preview.result,
        status: "triage",
        shortfalls: [{ task_id: "lab", missing_minutes: 30 }],
      },
    });
    expect(await screen.findByText("No todo cabe.")).toBeTruthy();
    expect(screen.queryByText("Not everything fits.")).toBeNull();
  });

  it("explains a plan that does not fit and offers ways to fix it", async () => {
    answer({
      preview: { ...preview, result: { status: "infeasible", sessions: [] } },
      constraints: { daily_max_minutes: 240 },
    });
    show();
    await userEvent.click(
      screen.getByRole("button", { name: "Crear mi plan" }),
    );
    expect(
      await screen.findByText(
        "Con lo que hay ahora, el trabajo no cabe en estas dos semanas.",
      ),
    ).toBeTruthy();
    expect(
      await screen.findByRole("heading", { name: "Formas de hacerlo caber" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", {
        name: "Crear el mejor plan de todos modos",
      }),
    ).toBeTruthy();
    expect(screen.getByText("Ahora tu límite es de 4 h al día.")).toBeTruthy();
    expect(screen.queryByText("Ways to make it fit")).toBeNull();
  });
});
