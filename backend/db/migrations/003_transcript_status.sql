-- NULL means the signal was stored before transcript status was recorded.
ALTER TABLE signals
    ADD COLUMN transcript_status TEXT
        CHECK (transcript_status IN ('provided', 'transcribed', 'no_speech', 'failed')),
    ADD COLUMN transcript_model TEXT;

CREATE INDEX signals_transcript_failed_idx ON signals (region_id, created_at)
    WHERE transcript_status = 'failed';
