import { useApiStore } from "@/stores/api";
import { PriceCharts } from "@/components/PriceCharts";
import { SimulatedScope, simulatedScopeOf } from "@/components/ui/SimulatedScope";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/**
 * The curve card under the price board. The observations are read here, by selector, so the
 * cockpit that places it does not subscribe to them. A separate file so the chart code stays a
 * lazy chunk.
 */
export function PriceCurves({ t }: { t: Translate }) {
  const markets = useApiStore((state) => state.normalizedMarkets);
  return (
    // The board above says once that every price is simulated; the curve card shares it.
    <SimulatedScope scope={simulatedScopeOf(markets.map((row) => /_sim/i.test(row.source_system ?? "")))}>
      <PriceCharts markets={markets} t={t} />
    </SimulatedScope>
  );
}
