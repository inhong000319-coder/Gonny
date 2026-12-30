import { Component, Suspense, lazy, useState, type ReactNode } from "react";

import "./gonny-map.css";
import type { GonnyMapProps } from "./types";

export type { GonnyMapProps, MapPin, MapLine, MapPinKind } from "./types";
export { addAccommodationPinDay } from "./day-filter";

const GonnyMapCore = lazy(() => import("./gonny-map-core"));

const FAILURE_MESSAGE = "지도를 불러오지 못했어요. 일정은 그대로 볼 수 있어요.";

function MapSkeleton({ heightPx }: { heightPx: number }) {
  return (
    <div className="gonny-map-root" style={{ height: heightPx }}>
      <div className="gonny-map-skeleton" role="status" aria-label="지도 불러오는 중">
        <span className="gonny-map-skeleton-dot" />
        <span className="gonny-map-skeleton-dot" />
        <span className="gonny-map-skeleton-dot" />
      </div>
    </div>
  );
}

function MapErrorFallback() {
  return (
    <div className="gonny-map-root" style={{ height: 96 }}>
      <div className="gonny-map-error">{FAILURE_MESSAGE}</div>
    </div>
  );
}

class MapChunkErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    // eslint-disable-next-line no-console
    console.error("GonnyMap failed to load", error);
  }

  render() {
    if (this.state.failed) return <MapErrorFallback />;
    return this.props.children;
  }
}

export type GonnyMapPublicProps = GonnyMapProps & {
  /** 좌표가 없어 지도에서 빠진 장소 수 - 있으면 안내 한 줄을 보여준다. */
  missingCoordinateCount?: number;
};

export function GonnyMap({ missingCoordinateCount, ...mapProps }: GonnyMapPublicProps) {
  const [runtimeFailed, setRuntimeFailed] = useState(false);

  if (runtimeFailed) {
    return <MapErrorFallback />;
  }

  return (
    <div>
      <MapChunkErrorBoundary>
        <Suspense fallback={<MapSkeleton heightPx={mapProps.heightPx} />}>
          <GonnyMapCore {...mapProps} onError={() => setRuntimeFailed(true)} />
        </Suspense>
      </MapChunkErrorBoundary>
      {missingCoordinateCount ? (
        <p className="gonny-map-missing-note">좌표가 없는 장소 {missingCoordinateCount}곳은 지도에 표시되지 않아요.</p>
      ) : null}
    </div>
  );
}
