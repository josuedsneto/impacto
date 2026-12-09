import { describe, expect, it } from "vitest";
import { rotuloUltimoAcesso } from "./uso-admin";

describe("rótulo do último acesso no painel de uso", () => {
  const agora = new Date("2026-12-09T12:00:00Z");
  const ha = (dias: number) => new Date(agora.getTime() - dias * 86_400_000).toISOString();

  it("mostra Nunca quando o usuário nunca entrou", () => {
    expect(rotuloUltimoAcesso(null, agora)).toBe("Nunca");
  });

  it("mostra Hoje e Ontem para os dois dias mais recentes", () => {
    expect(rotuloUltimoAcesso(ha(0), agora)).toBe("Hoje");
    expect(rotuloUltimoAcesso(ha(1), agora)).toBe("Ontem");
  });

  it("conta os dias a partir de 2", () => {
    expect(rotuloUltimoAcesso(ha(30), agora)).toBe("há 30 dias");
  });
});
