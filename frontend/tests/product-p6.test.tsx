import { renderToStaticMarkup } from 'react-dom/server';
import { describe,it,expect } from 'vitest';
import { ResultWorkspace } from '@/components/result-workspace';
import { successResult } from './fixtures';
import { OperationalDashboard } from '@/components/operational-dashboard';
describe('P6 ordinary-user result and operations',()=>{
 it('separates fulfilment from execution and surfaces issues and next steps',()=>{
  const html=renderToStaticMarkup(<ResultWorkspace result={successResult()} providedInputs={{}} fulfilment={{status:'unable_to_answer',issues:['Word physical pages cannot be verified'],next_steps:['Upload a PDF']}}/>);
  for(const value of ['Unable to answer','Issues requiring review','Recommended next steps','Upload a PDF','Advanced technical details'])expect(html).toContain(value);
  expect(html).not.toContain('<details open=""><summary><span>How Weave');
 });
 it('offers operational outcome, capability, duration and review analytics',()=>{
  const html=renderToStaticMarkup(<OperationalDashboard onOpen={()=>{}} onNewTask={()=>{}}/>);
  for(const label of ['Operational analytics','Outcomes','Capability usage','Processing time','Review outcomes','From (UTC)'])expect(html).toContain(label);
  expect(html).not.toContain('accuracy');
 });
});

import { readOperationalAnalytics } from '@/components/operational-analytics';
it('rejects malformed analytics rather than rendering invented values',()=>{
 expect(()=>readOperationalAnalytics({total:2})).toThrow('could not be read');
});

it('does not label execution bookkeeping as fully completed task outcomes',()=>{
 const html=renderToStaticMarkup(<OperationalDashboard onOpen={()=>{}} onNewTask={()=>{}}/>);
 expect(html).not.toContain('<span>Completed</span>');
 expect(html).not.toContain('<span>Awaiting review</span>');
});

import { includeCategories } from '@/components/operational-analytics';
it('shows required outcome categories at zero when no matching observations exist',()=>{
 const counts=includeCategories([{label:'partial',count:2}],['completed','partial','unable_to_answer','failed']);
 expect(counts).toEqual([{label:'completed',count:0},{label:'partial',count:2},{label:'unable_to_answer',count:0},{label:'failed',count:0}]);
});
