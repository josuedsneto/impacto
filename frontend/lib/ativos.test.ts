import { describe, expect, it } from "vitest";
import { ATIVOS, ATIVOS_ALERTA, nomeAtivo, unidadeAtivo } from "./ativos";

describe("ativos (LING-05)", () => {
  it("mostra o nome dos ativos conhecidos", () => {
    expect(nomeAtivo("SB=F")).toBe("Açúcar NY nº 11");
    expect(nomeAtivo("USDBRL=X")).toBe("Dólar (USD/BRL)");
    expect(nomeAtivo("CL=F")).toBe("Petróleo WTI");
  });

  it("mostra o próprio código quando o ativo não está no mapa (AC2)", () => {
    expect(nomeAtivo("SBH27.NYB")).toBe("SBH27.NYB");
    expect(unidadeAtivo("SBH27.NYB")).toBe("");
  });

  it("devolve a unidade do preço", () => {
    expect(unidadeAtivo("SB=F")).toBe("¢/lb");
  });

  it("reconhece os ativos novos de alerta, com nome e unidade", () => {
    expect(nomeAtivo("BZ=F")).toBe("Petróleo Brent");
    expect(unidadeAtivo("BZ=F")).toBe("US$/barril");
    expect(nomeAtivo("^BVSP")).toBe("Ibovespa");
    expect(nomeAtivo("PETR4.SA")).toBe("Petrobras (PETR4)");
    expect(unidadeAtivo("EURBRL=X")).toBe("R$/€");
  });

  it("não põe os ativos novos nos seletores das outras telas", () => {
    expect(Object.keys(ATIVOS)).toEqual(["SB=F", "USDBRL=X", "CL=F"]);
    expect(Object.keys(ATIVOS_ALERTA)).toHaveLength(14);
    expect(ATIVOS["BZ=F"]).toBeUndefined();
  });
});
