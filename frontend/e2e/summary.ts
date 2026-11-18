import { appendFileSync } from 'node:fs'
import path from 'node:path'
import type { FullConfig, Reporter, Suite, TestCase } from '@playwright/test/reporter'

// The GitHub job summary of a CI run: the tests that failed, and the ones that
// passed only on a retry (flaky), so that a flaky test shows even on a green run.
export default class Summary implements Reporter {
  private config?: FullConfig
  private suite?: Suite

  onBegin(config: FullConfig, suite: Suite) {
    this.config = config
    this.suite = suite
  }

  printsToStdio() {
    return false
  }

  onEnd() {
    const output = process.env.GITHUB_STEP_SUMMARY
    if (!output || !this.config || !this.suite) return
    const root = this.config.rootDir
    const name = (test: TestCase) =>
      `\`${path.relative(root, test.location.file)}:${test.location.line}\` ${test.titlePath().slice(3).join(' › ')}`
    const tests = this.suite.allTests()
    const failed = tests.filter((test) => test.outcome() === 'unexpected')
    const flaky = tests.filter((test) => test.outcome() === 'flaky')
    // GitHub shows the summary under the job's name, which says the shard.
    const lines = [
      `### End-to-end: ${tests.length} tests, ${failed.length} failed, ${flaky.length} flaky`,
    ]
    if (failed.length) lines.push('', 'Failed:', ...failed.map((test) => `- ${name(test)}`))
    if (flaky.length) {
      const attempts = (test: TestCase) => ` (passed on attempt ${test.results.length})`
      lines.push('', 'Flaky:', ...flaky.map((test) => `- ${name(test)}${attempts(test)}`))
    }
    appendFileSync(output, lines.join('\n') + '\n\n')
  }
}
