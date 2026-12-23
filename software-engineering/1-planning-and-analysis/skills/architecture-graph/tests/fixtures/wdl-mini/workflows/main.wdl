version 1.0

import "../tasks/align.wdl" as align
import "../tasks/qc.wdl" as qc
import "../types.wdl"

workflow Main {
  input {
    Sample sample
  }
  call align.bwa { input: reads = sample.reads }
  call align.bwa as bwa2 { input: reads = sample.reads }
  call qc.report { input: sam = bwa.sam }
  call summarise { input: sam = bwa2.sam }
}

task summarise {
  input {
    File sam
  }
  command <<<
    python3 /app/scripts/summarise.py ~{sam}  # writes summary.json
  >>>
}
