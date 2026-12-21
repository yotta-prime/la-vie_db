-- la-vie schema v5 (before v6, movement only): structure only, for the migration test.

CREATE TABLE course (
	id INTEGER NOT NULL, 
	path_id INTEGER, 
	position INTEGER NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	category VARCHAR(32) NOT NULL, 
	kind VARCHAR(32) NOT NULL, 
	daily_goal_min INTEGER, 
	url VARCHAR(500), 
	notes TEXT, 
	active BOOLEAN NOT NULL, 
	completed_at DATETIME, source_key VARCHAR(100), 
	PRIMARY KEY (id), 
	FOREIGN KEY(path_id) REFERENCES learning_path (id) ON DELETE SET NULL
);

CREATE TABLE course_step (
	id INTEGER NOT NULL, 
	course_id INTEGER NOT NULL, 
	position INTEGER NOT NULL, 
	title VARCHAR(200) NOT NULL, 
	detail TEXT, 
	url VARCHAR(500), 
	done_at DATETIME, source_key VARCHAR(100), event_date DATE, presenters TEXT, attendance VARCHAR(32), attendance_asked_at DATETIME, recording_notified_at DATETIME, event_time VARCHAR(5), 
	PRIMARY KEY (id), 
	FOREIGN KEY(course_id) REFERENCES course (id) ON DELETE CASCADE
);

CREATE TABLE flashcard (
	id INTEGER NOT NULL, 
	course_id INTEGER NOT NULL, 
	front TEXT NOT NULL, 
	back TEXT NOT NULL, 
	fsrs_state JSON, 
	due DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(course_id) REFERENCES course (id) ON DELETE CASCADE
);

CREATE TABLE hobby (
	id INTEGER NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE hobby_project (
	id INTEGER NOT NULL, 
	hobby_id INTEGER NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	url VARCHAR(500), 
	notes TEXT, 
	requires_course_id INTEGER, 
	requires_path_id INTEGER, 
	active BOOLEAN NOT NULL, 
	done_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(hobby_id) REFERENCES hobby (id) ON DELETE CASCADE, 
	FOREIGN KEY(requires_course_id) REFERENCES course (id) ON DELETE SET NULL, 
	FOREIGN KEY(requires_path_id) REFERENCES learning_path (id) ON DELETE SET NULL
);

CREATE TABLE learning_path (
	id INTEGER NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	category VARCHAR(32) NOT NULL, 
	description TEXT, 
	sequential BOOLEAN NOT NULL, 
	active BOOLEAN NOT NULL, source_key VARCHAR(100), 
	PRIMARY KEY (id)
);

CREATE TABLE log_entry (
	id INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	area VARCHAR(32) NOT NULL, 
	prompt_id INTEGER, 
	label VARCHAR(200), 
	routine_id INTEGER, 
	course_id INTEGER, 
	course_step_id INTEGER, 
	hobby_id INTEGER, 
	hobby_project_id INTEGER, 
	outcome VARCHAR(32), 
	duration_min INTEGER, 
	rating INTEGER, 
	note TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(prompt_id) REFERENCES prompt (id) ON DELETE SET NULL, 
	FOREIGN KEY(routine_id) REFERENCES routine (id) ON DELETE SET NULL, 
	FOREIGN KEY(course_id) REFERENCES course (id) ON DELETE SET NULL, 
	FOREIGN KEY(course_step_id) REFERENCES course_step (id) ON DELETE SET NULL, 
	FOREIGN KEY(hobby_id) REFERENCES hobby (id) ON DELETE SET NULL, 
	FOREIGN KEY(hobby_project_id) REFERENCES hobby_project (id) ON DELETE SET NULL
);

CREATE TABLE micro_move (
	id INTEGER NOT NULL, 
	text TEXT NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE movement_plan (
	id INTEGER NOT NULL, 
	day DATE NOT NULL, 
	slot VARCHAR(10) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_movement_plan_day_slot UNIQUE (day, slot)
);

CREATE TABLE pause (
	id INTEGER NOT NULL, 
	area VARCHAR(32), 
	until DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE prompt (
	id INTEGER NOT NULL, 
	area VARCHAR(32) NOT NULL, 
	kind VARCHAR(40) NOT NULL, 
	payload JSON, 
	scheduled_for DATETIME NOT NULL, 
	sent_at DATETIME, 
	telegram_message_id INTEGER, 
	status VARCHAR(32) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE routine (
	id INTEGER NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	duration_min INTEGER, 
	active BOOLEAN NOT NULL, url VARCHAR(500), notes TEXT, series VARCHAR(160), series_url VARCHAR(500), section VARCHAR(200), section_url VARCHAR(500), position INTEGER NOT NULL DEFAULT 0, intro TEXT, outro TEXT, source_key VARCHAR(100), 
	PRIMARY KEY (id)
);

CREATE TABLE routine_step (
	id INTEGER NOT NULL, 
	routine_id INTEGER NOT NULL, 
	position INTEGER NOT NULL, 
	text TEXT NOT NULL, 
	duration_sec INTEGER, url VARCHAR(500), 
	PRIMARY KEY (id), 
	FOREIGN KEY(routine_id) REFERENCES routine (id) ON DELETE CASCADE
);

CREATE TABLE schedule_rule (
	id INTEGER NOT NULL, 
	hobby_id INTEGER, 
	course_id INTEGER, 
	method VARCHAR(32) NOT NULL, 
	sessions_per_week INTEGER, 
	weekdays JSON, 
	start_date DATE, 
	end_date DATE, 
	weight FLOAT NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT rule_targets_one_item CHECK ((hobby_id IS NULL) != (course_id IS NULL)), 
	FOREIGN KEY(hobby_id) REFERENCES hobby (id) ON DELETE CASCADE, 
	FOREIGN KEY(course_id) REFERENCES course (id) ON DELETE CASCADE
);

CREATE TABLE schema_version (version INTEGER NOT NULL);

CREATE TABLE setting (
	"key" VARCHAR(64) NOT NULL, 
	value JSON NOT NULL, 
	PRIMARY KEY ("key")
);

CREATE UNIQUE INDEX ix_course_source_key ON course (source_key);

CREATE UNIQUE INDEX ix_course_step_source_key ON course_step (source_key);

CREATE INDEX ix_flashcard_due ON flashcard (due);

CREATE UNIQUE INDEX ix_learning_path_source_key ON learning_path (source_key);

CREATE INDEX ix_log_entry_created_at ON log_entry (created_at);

CREATE INDEX ix_movement_plan_day ON movement_plan (day);

CREATE INDEX ix_prompt_scheduled_for ON prompt (scheduled_for);

CREATE UNIQUE INDEX ix_routine_source_key ON routine (source_key);
