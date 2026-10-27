package main

import (
	"errors"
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

func TestCloseoutCompletionStates(t *testing.T) {
	for _, test := range []struct {
		name      string
		statuses  []string
		wantError bool
	}{
		{"all successful", []string{"SUCCEEDED", "SUCCEEDED"}, false},
		{"failed", []string{"FAILED"}, true},
		{"unknown", []string{"UNKNOWN"}, true},
		{"missing", nil, true},
	} {
		t.Run(test.name, func(t *testing.T) {
			c := &CmdCompute{compute: cloudcompute.CloudCompute{ComputeProvider: closeoutStatusProvider{statuses: test.statuses}}}
			err := c.WaitForJobs()
			if (err != nil) != test.wantError {
				t.Fatalf("unexpected completion result: %v", err)
			}
		})
	}
	sentinel := errors.New("status transport failed")
	c := &CmdCompute{compute: cloudcompute.CloudCompute{ComputeProvider: closeoutStatusProvider{err: sentinel}}}
	if err := c.WaitForJobs(); !errors.Is(err, sentinel) {
		t.Fatalf("lost status error: %v", err)
	}
}

type closeoutSequenceProvider struct {
	cloudcompute.ComputeProvider
	calls int
}

func (p *closeoutSequenceProvider) Status(_ string, q cloudcompute.JobsSummaryQuery) error {
	p.calls++
	state := "RUNNING"
	if p.calls == 2 {
		state = "SUCCEEDED"
	}
	q.JobSummaryFunction([]cloudcompute.JobSummary{{JobId: "failed", Status: "FAILED"}, {JobId: "active", Status: state}})
	return nil
}
func TestCloseoutWaitsForOtherJobsAfterFailure(t *testing.T) {
	p := &closeoutSequenceProvider{}
	c := &CmdCompute{compute: cloudcompute.CloudCompute{ComputeProvider: p}}
	if err := c.WaitForJobs(); err == nil || p.calls != 2 {
		t.Fatalf("completion returned before active jobs terminated: %v, calls %d", err, p.calls)
	}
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
