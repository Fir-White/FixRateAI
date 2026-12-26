BEGIN;

CREATE TABLE source_workbook_norm_reviews (
    site_id UUID NOT NULL,
    book_id UUID NOT NULL,
    version INTEGER NOT NULL,
    sheet TEXT NOT NULL,
    source_row INTEGER NOT NULL,
    link_revision INTEGER NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    action TEXT NOT NULL CHECK (action IN ('accept','correct','reject')),
    previous_candidate JSONB NOT NULL CHECK (jsonb_typeof(previous_candidate)='object'),
    reviewed_candidate JSONB CHECK (jsonb_typeof(reviewed_candidate)='object'),
    reason TEXT NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 1000),
    author_id UUID NOT NULL REFERENCES users(user_id),
    decided_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id,book_id,version,sheet,source_row,link_revision,revision),
    FOREIGN KEY (site_id,book_id,version,sheet,source_row,link_revision) REFERENCES
        source_workbook_row_links(site_id,book_id,version,sheet,source_row,revision) ON DELETE CASCADE,
    CHECK ((action='reject')=(reviewed_candidate IS NULL))
);

COMMIT;
