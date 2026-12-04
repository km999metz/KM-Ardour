/* KM hearing-compensation diagnostics. No audio policy is defined here. */
#ifndef __ardour_km_hearing_compensation_h__
#define __ardour_km_hearing_compensation_h__

#include <string>

#include "ardour/libardour_visibility.h"

namespace ARDOUR {

enum class KMHearingCompensationState {
	UnsupportedBackend,
	EngineStopped,
	WaitingForAudio,
	Disabled,
	InvalidProfile,
	ZeroCorrection,
	UnsupportedRoute,
	UnrecognizedSource,
	RouteUnavailable,
	RouteMonitoringUnavailable,
	NonStereoOutput,
	UnapprovedOutput,
	NoSession,
	Recording,
	Exporting,
	LatencyMeasurement,
	AudioUnavailable,
	Transitioning,
	Active
};

/* Diagnostic reason from the last engine cycle; does not control eligibility. */
LIBARDOUR_API KMHearingCompensationState km_hc_playback_status ();

/* Returned to the GUI only. The audio callback publishes the enum, not strings. */
struct KMHearingCompensationStatus {
	KMHearingCompensationState state;
	std::string output;
};

} // namespace ARDOUR

#endif
