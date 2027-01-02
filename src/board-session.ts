import { useState } from 'react';
import { useLocation } from 'react-router-dom';
import type { BoardSelection } from './FinanceBoard';
import type { Session } from './types';
export let lastBoard:
  | { scope: string; period: string; selection: BoardSelection; money: boolean; entry: string }
  | undefined;

// A history entry without a period in its URL may still represent a resolved month.
// Only restore the selection, never carry amounts or permissions between visits.
export function useBoardPeriod(scope: string, initialPeriod?: string) {
  const { key: entry } = useLocation();
  const [period, setPeriod] = useState(
    () =>
      initialPeriod ||
      (lastBoard?.scope === scope && lastBoard.entry === entry ? lastBoard.period : ''),
  );
  return { period, setPeriod, entry };
}

export type BoardProps = {
  initialCompanyId?: string;
  onCompanyChange?: (id: string) => void;
  session: Session;
  initialPeriod?: string;
  onPeriodChange?: (period: string) => void;
  onOpenBook?: (id: string, row?: import('./FirmCloseMatrix').CloseMatrixRow) => void;
  restricted?: boolean;
};
export function rememberBoard(value: NonNullable<typeof lastBoard>) {
  lastBoard = value;
}
