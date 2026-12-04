from uuid import UUID

from temporalio import activity

from nagi.apps.intelligence.schemas.workflows import (
    AnalyzeIntelligenceAdTranscriptionActivityInput,
    AnalyzeIntelligenceAdTranscriptionActivityOutput,
    PersistIntelligenceAdTranscriptionActivityInput,
    PollIntelligenceAdTranscriptionResultActivityInput,
    PollIntelligenceAdTranscriptionResultActivityOutput,
    PrepareIntelligenceAdTranscriptionSubmissionActivityInput,
    PrepareIntelligenceAdTranscriptionSubmissionActivityOutput,
    SubmitIntelligenceAdTranscriptionActivityInput,
    SubmitIntelligenceAdTranscriptionActivityOutput,
)
from nagi.apps.transcription.schemas.dataclasses.core import (
    AdCardTranscriptionSubmission,
    TranscriptionAnalysisResult,
)
from nagi.apps.transcription.services.transcription_pipeline import (
    analyze_intelligence_ad_transcription,
    persist_intelligence_ad_transcription,
    poll_intelligence_ad_transcription_result,
    prepare_intelligence_ad_transcription_submission,
    submit_intelligence_ad_transcription,
)
from nagi.extensions.tracing import trace_temporal_activity


@activity.defn
@trace_temporal_activity()
async def prepare_intelligence_ad_transcription_submission_activity(
    activity_input: PrepareIntelligenceAdTranscriptionSubmissionActivityInput,
) -> PrepareIntelligenceAdTranscriptionSubmissionActivityOutput | None:
    submission = prepare_intelligence_ad_transcription_submission(ad_id=activity_input.ad_id)
    if submission is None:
        return None

    return PrepareIntelligenceAdTranscriptionSubmissionActivityOutput(
        ad_id=submission.ad_id,
        ad_card_id=submission.ad_card_id,
        cloud_storage_url=submission.cloud_storage_url,
    )


@activity.defn
@trace_temporal_activity()
async def submit_intelligence_ad_transcription_activity(
    activity_input: SubmitIntelligenceAdTranscriptionActivityInput,
) -> SubmitIntelligenceAdTranscriptionActivityOutput:
    submission = await submit_intelligence_ad_transcription(
        submission=AdCardTranscriptionSubmission(
            ad_id=activity_input.ad_id,
            ad_card_id=activity_input.ad_card_id,
            cloud_storage_url=activity_input.cloud_storage_url,
        ),
    )
    return SubmitIntelligenceAdTranscriptionActivityOutput(
        ad_id=activity_input.ad_id,
        ad_card_id=activity_input.ad_card_id,
        transcription_id=submission.transcription_id,
        request_id=submission.request_id,
    )


@activity.defn
@trace_temporal_activity()
async def poll_transcription_result_activity(
    activity_input: PollIntelligenceAdTranscriptionResultActivityInput,
) -> PollIntelligenceAdTranscriptionResultActivityOutput:
    provider_response = await poll_intelligence_ad_transcription_result(
        transcription_id=activity_input.transcription_id,
    )
    return PollIntelligenceAdTranscriptionResultActivityOutput(
        completed=provider_response is not None,
        provider_response=provider_response,
    )


@activity.defn
@trace_temporal_activity()
async def analyze_intelligence_ad_transcription_activity(
    activity_input: AnalyzeIntelligenceAdTranscriptionActivityInput,
) -> AnalyzeIntelligenceAdTranscriptionActivityOutput:
    analysis_result = await analyze_intelligence_ad_transcription(
        ad_id=activity_input.ad_id,
        ad_card_id=activity_input.ad_card_id,
        provider_response=activity_input.provider_response,
    )
    return AnalyzeIntelligenceAdTranscriptionActivityOutput(
        merged_segments=analysis_result.merged_segments,
        llm_analysis=analysis_result.llm_analysis,
    )


@activity.defn
@trace_temporal_activity()
async def persist_intelligence_ad_transcription_activity(
    activity_input: PersistIntelligenceAdTranscriptionActivityInput,
) -> UUID:
    return persist_intelligence_ad_transcription(
        ad_id=activity_input.ad_id,
        ad_card_id=activity_input.ad_card_id,
        provider_response=activity_input.provider_response,
        analysis_result=TranscriptionAnalysisResult(
            merged_segments=activity_input.merged_segments,
            llm_analysis=activity_input.llm_analysis,
        ),
    )
