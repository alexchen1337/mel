from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

from nagi.apps.intelligence.schemas.workflows import (
    AnalyzeIntelligenceAdTranscriptionActivityInput,
    PersistIntelligenceAdTranscriptionActivityInput,
    PollIntelligenceAdTranscriptionResultActivityInput,
    PrepareIntelligenceAdTranscriptionSubmissionActivityInput,
    SubmitIntelligenceAdTranscriptionActivityInput,
    TranscribeIntelligenceAdWorkflowInput,
    TranscribeIntelligenceAdWorkflowOutput,
)
from nagi.apps.intelligence.tasks.activities.transcription import (
    analyze_intelligence_ad_transcription_activity,
    persist_intelligence_ad_transcription_activity,
    poll_transcription_result_activity,
    prepare_intelligence_ad_transcription_submission_activity,
    submit_intelligence_ad_transcription_activity,
)
from nagi.extensions.clients.temporal import temporal_registry
from nagi.extensions.tracing import trace_temporal_workflow_run
from nagi.workers.enums import TemporalTaskQueue


@workflow.defn
class TranscribeIntelligenceAdWorkflow:
    @workflow.run
    @trace_temporal_workflow_run()
    async def run(
        self, params: TranscribeIntelligenceAdWorkflowInput
    ) -> TranscribeIntelligenceAdWorkflowOutput:
        prepare_result = await workflow.execute_activity(
            prepare_intelligence_ad_transcription_submission_activity,
            PrepareIntelligenceAdTranscriptionSubmissionActivityInput(ad_id=params.ad_id),
            start_to_close_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(maximum_attempts=2),
        )
        if prepare_result is None:
            return TranscribeIntelligenceAdWorkflowOutput(transcription_id=None)

        submit_result = await workflow.execute_activity(
            submit_intelligence_ad_transcription_activity,
            SubmitIntelligenceAdTranscriptionActivityInput(
                ad_id=prepare_result.ad_id,
                ad_card_id=prepare_result.ad_card_id,
                cloud_storage_url=prepare_result.cloud_storage_url,
            ),
            start_to_close_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )

        poll_interval_seconds = max(params.poll_interval_seconds, 1)
        max_poll_interval_seconds = max(params.max_poll_interval_seconds, poll_interval_seconds)
        max_poll_attempts = max(params.max_poll_attempts, 1)
        current_poll_interval_seconds = poll_interval_seconds
        provider_response = None

        for poll_attempt in range(max_poll_attempts):
            poll_result = await workflow.execute_activity(
                poll_transcription_result_activity,
                PollIntelligenceAdTranscriptionResultActivityInput(
                    transcription_id=submit_result.transcription_id,
                ),
                start_to_close_timeout=timedelta(minutes=2),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            if poll_result.completed and poll_result.provider_response is not None:
                provider_response = poll_result.provider_response
                break

            if poll_attempt == max_poll_attempts - 1:
                raise TimeoutError(
                    "Timed out waiting for ElevenLabs transcription result "
                    f"(ad_id={params.ad_id}, transcription_id={submit_result.transcription_id})"
                )

            await workflow.sleep(timedelta(seconds=current_poll_interval_seconds))
            current_poll_interval_seconds = min(
                current_poll_interval_seconds * 2,
                max_poll_interval_seconds,
            )

        if provider_response is None:
            raise ValueError("Provider response missing after successful transcription polling")

        analyze_result = await workflow.execute_activity(
            analyze_intelligence_ad_transcription_activity,
            AnalyzeIntelligenceAdTranscriptionActivityInput(
                ad_id=prepare_result.ad_id,
                ad_card_id=prepare_result.ad_card_id,
                provider_response=provider_response,
            ),
            start_to_close_timeout=timedelta(minutes=10),
            retry_policy=RetryPolicy(maximum_attempts=2),
        )

        transcription_id = await workflow.execute_activity(
            persist_intelligence_ad_transcription_activity,
            PersistIntelligenceAdTranscriptionActivityInput(
                ad_id=prepare_result.ad_id,
                ad_card_id=prepare_result.ad_card_id,
                provider_response=provider_response,
                merged_segments=analyze_result.merged_segments,
                llm_analysis=analyze_result.llm_analysis,
            ),
            start_to_close_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(maximum_attempts=2),
        )
        return TranscribeIntelligenceAdWorkflowOutput(transcription_id=transcription_id)


temporal_registry.register_workflow(
    TranscribeIntelligenceAdWorkflow, TemporalTaskQueue.INTELLIGENCE
)
temporal_registry.register_activity(
    prepare_intelligence_ad_transcription_submission_activity,
    TemporalTaskQueue.INTELLIGENCE,
)
temporal_registry.register_activity(
    submit_intelligence_ad_transcription_activity,
    TemporalTaskQueue.INTELLIGENCE,
)
temporal_registry.register_activity(
    poll_transcription_result_activity,
    TemporalTaskQueue.INTELLIGENCE,
)
temporal_registry.register_activity(
    analyze_intelligence_ad_transcription_activity,
    TemporalTaskQueue.INTELLIGENCE,
)
temporal_registry.register_activity(
    persist_intelligence_ad_transcription_activity,
    TemporalTaskQueue.INTELLIGENCE,
)
