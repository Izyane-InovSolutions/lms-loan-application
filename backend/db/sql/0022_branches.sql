ALTER TABLE "users" ADD COLUMN "branch_id" text;--> statement-breakpoint
ALTER TABLE "applications" ADD COLUMN "branch_id" text;--> statement-breakpoint
CREATE INDEX "applications_branch_idx" ON "applications" USING btree ("branch_id");--> statement-breakpoint
CREATE INDEX "users_branch_idx" ON "users" USING btree ("branch_id");
