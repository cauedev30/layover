import { afterEach, describe, expect, it, vi } from "vitest";
import {
  API_URL,
  ApiError,
  decide,
  describeError,
  getConversation,
  listApprovals,
  listScenarios,
  sendMessage,
  startConversation,
} from "./api";

const BASE = API_URL;

function stubFetch(response: Response | Error) {
  const fetchMock = vi.fn<typeof fetch>(async () => {
    if (response instanceof Error) throw response;
    return response;
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("requests", () => {
  it("returns the body of a 201", async () => {
    const fetchMock = stubFetch(json({ id: "c1" }, 201));

    const view = await startConversation("delay-5h");

    expect(view).toEqual({ id: "c1" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`${BASE}/api/conversations`);
    expect(init?.method).toBe("POST");
    expect(init?.body).toBe(JSON.stringify({ scenario_id: "delay-5h" }));
  });

  it("lists the scenarios with a GET", async () => {
    const fetchMock = stubFetch(json([{ id: "delay-5h" }]));

    expect(await listScenarios()).toEqual([{ id: "delay-5h" }]);
    expect(fetchMock.mock.calls[0][0]).toBe(`${BASE}/api/scenarios`);
  });

  it("gets a conversation by id", async () => {
    const fetchMock = stubFetch(json({ id: "c1" }));

    await getConversation("c1");

    expect(fetchMock.mock.calls[0][0]).toBe(`${BASE}/api/conversations/c1`);
  });

  it("sends a message as JSON", async () => {
    const fetchMock = stubFetch(json({ id: "c1" }));

    await sendMessage("c1", "Olá");

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`${BASE}/api/conversations/c1/messages`);
    expect(init?.body).toBe(JSON.stringify({ text: "Olá" }));
    expect(new Headers(init?.headers).get("Content-Type")).toBe("application/json");
  });

  it("filters approvals by status in the query", async () => {
    const fetchMock = stubFetch(json([]));

    await listApprovals("pending");

    expect(fetchMock.mock.calls[0][0]).toBe(`${BASE}/api/approvals?status=pending`);
  });

  it("lists every approval when no status is given", async () => {
    const fetchMock = stubFetch(json([]));

    await listApprovals();

    expect(fetchMock.mock.calls[0][0]).toBe(`${BASE}/api/approvals`);
  });

  it("sends the decision and the note as JSON", async () => {
    const fetchMock = stubFetch(json({ id: "r1" }));

    await decide("r1", "approve", null);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`${BASE}/api/approvals/r1/decision`);
    expect(init?.method).toBe("POST");
    expect(init?.body).toBe(JSON.stringify({ decision: "approve", note: null }));
    expect(new Headers(init?.headers).get("Content-Type")).toBe("application/json");
  });
});

describe("errors", () => {
  it("throws ApiError with the code and status of the error shape", async () => {
    stubFetch(json({ error: { code: "conversation_busy", message: "busy" } }, 409));

    const failure = await sendMessage("c1", "oi").catch((e: unknown) => e);

    expect(failure).toBeInstanceOf(ApiError);
    expect(failure).toMatchObject({ code: "conversation_busy", status: 409, message: "busy" });
  });

  it("throws http_error when the body is not the error shape", async () => {
    stubFetch(new Response("<html>Bad gateway</html>", { status: 502 }));

    const failure = await getConversation("c1").catch((e: unknown) => e);

    expect(failure).toBeInstanceOf(ApiError);
    expect(failure).toMatchObject({ code: "http_error", status: 502 });
  });

  it("throws http_error when a JSON body has another shape", async () => {
    stubFetch(json({ detail: "nope" }, 500));

    await expect(getConversation("c1")).rejects.toMatchObject({ code: "http_error", status: 500 });
  });

  it("throws http_error when a 2xx answer is not JSON", async () => {
    stubFetch(new Response("ok", { status: 200 }));

    await expect(listScenarios()).rejects.toMatchObject({ code: "http_error", status: 200 });
  });

  it("throws network_error with status 0 when fetch rejects", async () => {
    stubFetch(new TypeError("Failed to fetch"));

    const failure = await listScenarios().catch((e: unknown) => e);

    expect(failure).toBeInstanceOf(ApiError);
    expect(failure).toMatchObject({ code: "network_error", status: 0 });
  });
});

describe("API_URL", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it("falls back to localhost when the variable is empty", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "");
    vi.resetModules();

    const fresh = await import("./api");

    expect(fresh.API_URL).toBe("http://localhost:8000");
  });

  it("uses the variable when it is set, without a trailing slash", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://api.example.test/");
    vi.resetModules();

    const fresh = await import("./api");

    expect(fresh.API_URL).toBe("https://api.example.test");
  });
});

describe("describeError", () => {
  it.each([
    [
      "network_error",
      "Não foi possível falar com o atendimento. Confira se a API está no ar e tente de novo.",
    ],
    [
      "service_unavailable",
      "O atendimento está sem banco de dados no momento. Tente de novo em instantes.",
    ],
    ["conversation_busy", "Aguarde: sua mensagem anterior ainda está sendo processada."],
    ["awaiting_approval", "Aguarde a decisão do atendente para continuar."],
    [
      "conversation_not_found",
      "Esta conversa não existe mais. Escolha uma situação para começar de novo.",
    ],
    ["approval_not_found", "Este pedido não existe mais."],
    ["scenario_not_found", "Esta situação não existe."],
    ["invalid_request", "A mensagem precisa ter entre 1 e 1.000 caracteres."],
    [
      "mode_unavailable",
      "Esta conversa foi feita com o modelo real, que não está ligado agora. Escolha uma situação para começar de novo.",
    ],
    [
      "turn_limit_reached",
      "Esta conversa chegou ao limite de mensagens da demonstração. Escolha outra situação para começar uma nova.",
    ],
    ["internal_error", "Algo deu errado do nosso lado. Tente de novo."],
    ["http_error", "Algo deu errado do nosso lado. Tente de novo."],
  ] as const)("%s", (code, text) => {
    expect(describeError(new ApiError(code, "x", 400))).toBe(text);
  });

  it("falls back for anything that is not an ApiError", () => {
    expect(describeError(new Error("boom"))).toBe("Algo deu errado do nosso lado. Tente de novo.");
    expect(describeError("x")).toBe("Algo deu errado do nosso lado. Tente de novo.");
  });
});
