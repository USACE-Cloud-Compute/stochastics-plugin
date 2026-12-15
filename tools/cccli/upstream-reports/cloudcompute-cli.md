I reproduced a local Docker completion-reporting defect at `b7cca2a917332db3dae88a0d0a9293bee2c2fda9`.

`CmdCompute.WaitForJobs` counts active states but does not distinguish successful completion from a terminal `FAILED` job. It returns no error, and the run command returns success. Status-query errors are also ignored. A local qualification script can therefore report success when required jobs failed.

Expected: the local command waits for active jobs to terminate and exits nonzero when any required job fails, a status query fails, or a required status is missing/unknown. This should not make remote asynchronous submission wait for completion.

Save this standalone regression as `src/cmd/closeout_completion_test.go`, then run from `src` with Go 1.25.0:

```sh
go test -race -run TestCloseoutFailedJobIsAnError -count=1 ./cmd
```

Unpatched: `terminal FAILED job was reported as successful completion`. Patched: the test passes. Reflection lets the identical regression test the original void method and the proposed error-returning method. The provider is synthetic; no Docker daemon, credentials or cloud account is needed for this unit reproduction.

The attached patch returns completion errors through the local run command, waits for other active jobs even after observing failure, and stops if creating the requested CSV job store fails. Additional patched tests cover successful, failed, unknown and empty status lists, status-query errors, and failed-plus-running jobs. A separate real local plugin process exiting 23 produced CLI exit 1 and a FAILED job diagnostic. Remote submission remains asynchronous. Cancellation policy and provider internals are outside this report.

The proposed patch is offered for maintainer review; no upstream adoption is implied.

<details><summary>Standalone regression</summary>

```go
package main

import (
	"reflect"
	"testing"

	"github.com/usace-cloud-compute/cloudcompute"
)

type closeoutStatusProvider struct {
	cloudcompute.ComputeProvider
	statuses []string
	err      error
}

func (p closeoutStatusProvider) Status(_ string, query cloudcompute.JobsSummaryQuery) error {
	if p.err != nil {
		return p.err
	}
	summaries := make([]cloudcompute.JobSummary, len(p.statuses))
	for i, status := range p.statuses {
		summaries[i] = cloudcompute.JobSummary{JobId: "job", Status: status}
	}
	query.JobSummaryFunction(summaries)
	return nil
}

func TestCloseoutFailedJobIsAnError(t *testing.T) {
	c := &CmdCompute{compute: cloudcompute.CloudCompute{ComputeProvider: closeoutStatusProvider{statuses: []string{"SUCCEEDED", "FAILED"}}}}
	// Reflect only to let the same regression run against upstream's void
	// WaitForJobs and the patched error-returning method.
	result := reflect.ValueOf(c.WaitForJobs).Call(nil)
	if len(result) != 1 || result[0].IsNil() {
		t.Fatal("terminal FAILED job was reported as successful completion")
	}
}

```
</details>

<details><summary>Proposed patch</summary>

```diff
diff --git a/src/cmd/compute.go b/src/cmd/compute.go
index 04a284d..43e41e8 100644
--- a/src/cmd/compute.go
+++ b/src/cmd/compute.go
@@ -302,18 +302,25 @@ func buildEventGenerator(computeManifests []ComputeManifest, config *CmdComputeC
 }
 
 // WaitForJobs continuously monitors the status of jobs associated with a compute instance.
-// It periodically checks if any jobs are still running. If no jobs are found in the "RUNNING" state,
-// it sets the `jobsRunning` flag to false and prints "Shutting Down".
-func (c *CmdCompute) WaitForJobs() {
+// It waits for active jobs to terminate and requires every reported job to have
+// succeeded. Status-query failures, missing statuses, and unknown/failed terminal
+// states return an error; this method is used only for the local Docker provider.
+func (c *CmdCompute) WaitForJobs() error {
 	jobsRunning := true
+	var completionErr error
 	for jobsRunning {
 		time.Sleep(1 * time.Second)
-		c.compute.Status(JobsSummaryQuery{
+		observed := false
+		err := c.compute.Status(JobsSummaryQuery{
 			QueryLevel: "COMPUTE",
 			QueryValue: JobNameParts{
 				Compute: c.compute.ID.String(),
 			},
 			JobSummaryFunction: func(summaries []JobSummary) {
+				observed = true
+				if len(summaries) == 0 {
+					completionErr = fmt.Errorf("compute %s returned no job statuses", c.compute.ID)
+				}
 				count := 0
 				for _, summary := range summaries {
 					if summary.Status == STATUS_RUNNING ||
@@ -322,6 +329,8 @@ func (c *CmdCompute) WaitForJobs() {
 						summary.Status == STATUS_STARTING ||
 						summary.Status == STATUS_RUNNABLE {
 						count++
+					} else if summary.Status != "SUCCEEDED" {
+						completionErr = fmt.Errorf("job %s ended with status %q", summary.JobId, summary.Status)
 					}
 				}
 				if count == 0 {
@@ -330,7 +339,14 @@ func (c *CmdCompute) WaitForJobs() {
 				}
 			},
 		})
+		if err != nil {
+			return fmt.Errorf("query compute status: %w", err)
+		}
+		if !observed {
+			return fmt.Errorf("compute status query returned no response")
+		}
 	}
+	return completionErr
 }
 
 func awsCompute(compute *CmdComputeConfig) (ComputeProvider, error) {
diff --git a/src/cmd/main.go b/src/cmd/main.go
index cf199f7..df5ac13 100644
--- a/src/cmd/main.go
+++ b/src/cmd/main.go
@@ -56,6 +56,7 @@ var (
 				jobStoreWriter, err := utils.NewCsvJobStore(jobStore)
 				if err != nil {
 					fmt.Fprintln(os.Stderr, "Error creating Job Store file:", err)
+					return err
 				}
 				compute.jobStore = jobStoreWriter
 			}
@@ -76,7 +77,7 @@ var (
 			compute.Run()
 
 			if compute.providerType == DOCKER_PROVIDER {
-				compute.WaitForJobs()
+				return compute.WaitForJobs()
 			}
 			return nil
 		},

```
</details>
