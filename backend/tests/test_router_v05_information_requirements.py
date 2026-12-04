"""Synthetic software contracts only, never protected study examples."""
import hashlib,itertools,json
from pathlib import Path
import pytest
from pydantic import ValidationError
from app.llm.base import LLMProvider,LLMResponse,LLMUsage
from app.routing.router_v05_information_requirements import (
 InformationRequirementsResult,PROMPT_SHA256,PROMPT_VERSION,ROUTER_VERSION,
 SYSTEM_PROMPT,route_v05_information_requirements)
from app.routing.router_v04 import route_v04
from app.routing import DEFAULT_ROUTER
from app.schemas.routing import RouteDecision
from app.schemas.classification import ClassificationResult

class SyntheticProvider(LLMProvider):
 def __init__(self,flags=(False,False,False),content=None):
  self.flags=flags;self.content=content;self.calls=[]
 def complete_json(self,*,system_prompt,user_prompt):
  self.calls.append((system_prompt,user_prompt))
  data=dict(zip(('needs_document','needs_research','needs_drafting'),self.flags))
  data.update(unsupported_side_effect_requested=False,document_reason='Synthetic input explanation',research_reason='Synthetic source explanation',drafting_reason='Synthetic output explanation')
  return LLMResponse(content=self.content if self.content is not None else json.dumps(data),model='software-fixture',usage=LLMUsage())

def labels():
 return ClassificationResult(trigger='internal',recurrence='one_time',information_dependency='internal_only',beneficiary='internal',execution_complexity='atomic')

@pytest.mark.parametrize('bits',list(itertools.product([False,True],repeat=3)))
def test_all_subsets_and_canonical_typed_result(bits):
 provider=SyntheticProvider(bits)
 decision=route_v05_information_requirements('Synthetic placeholder request',labels(),provider)
 assert isinstance(decision,RouteDecision)
 assert [a.value for a in decision.agents]==[a for a,on in zip(('document','research','drafting'),bits) if on]
 assert decision.router_version==ROUTER_VERSION
 assert len(provider.calls)==1
 assert provider.calls[0][0]==SYSTEM_PROMPT
 assert 'SAVED TRIBE CONTEXT' in provider.calls[0][1]

@pytest.mark.parametrize('content',['not json','{}','{"needs_document": "true"}',json.dumps({'needs_document':True,'needs_research':False,'needs_drafting':False,'unsupported_side_effect_requested':False,'document_reason':'x','research_reason':'x','drafting_reason':'x','unexpected':'no'})])
def test_invalid_provider_output_propagates_without_retry_or_fake_route(content):
 provider=SyntheticProvider(content=content)
 with pytest.raises(ValidationError):route_v05_information_requirements('Synthetic placeholder request',labels(),provider)
 assert len(provider.calls)==1

def test_strict_flags_empty_reasons_and_production_default():
 data={'needs_document':True,'needs_research':False,'needs_drafting':False,'unsupported_side_effect_requested':True,'document_reason':'x','research_reason':'x','drafting_reason':'x'}
 for bad in ('true',1,None):
  with pytest.raises(ValidationError):InformationRequirementsResult.model_validate({**data,'needs_research':bad})
 with pytest.raises(ValidationError):InformationRequirementsResult.model_validate({**data,'document_reason':''})
 assert DEFAULT_ROUTER is route_v04
 assert 'experimental' in ROUTER_VERSION

def test_unsupported_flag_does_not_add_agents():
 data={'needs_document':False,'needs_research':False,'needs_drafting':False,'unsupported_side_effect_requested':True,'document_reason':'No consumption','research_reason':'No public lookup','drafting_reason':'No composition'}
 result=route_v05_information_requirements('Synthetic actuator operation',labels(),SyntheticProvider(content=json.dumps(data)))
 assert result.agents==[]

def test_prompt_contract_and_hash():
 assert hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()==PROMPT_SHA256
 assert 'r1' in PROMPT_VERSION
 assert 'supplied-materials-only' in SYSTEM_PROMPT
 assert 'A research verb is not necessary' in SYSTEM_PROMPT
 assert 'factual values' in SYSTEM_PROMPT
 assert 'legal' in SYSTEM_PROMPT and 'do not establish a gap' in SYSTEM_PROMPT
 assert 'EXAMPLE' not in SYSTEM_PROMPT.upper()
 assert 'LAW-00' not in SYSTEM_PROMPT and 'PARTNER-0' not in SYSTEM_PROMPT
