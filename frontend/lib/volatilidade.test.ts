import { describe, expect, it } from "vitest";
import { anualParaDiaria, diariaParaAnual } from "./volatilidade";

describe("volatilidade anual e diária", () => {
  it("divide a anual por √252", () => {
    expect(anualParaDiaria(25)).toBeCloseTo(0.25 / Math.sqrt(252), 12);
  });

  it("ida e volta devolvem o valor original", () => {
    expect(diariaParaAnual(anualParaDiaria(32))).toBeCloseTo(0.32, 12);
  });
});
