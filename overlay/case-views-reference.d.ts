import type {ClaimSnapshot} from "./workboard-claim-progress";
import type {CaseRequest,CaseCatalog} from "./asset-case-model";
import type {RecordRow} from "./case-matters";
export function mountCasePage(root:HTMLElement,options:{project:string;catalog:CaseCatalog;actor:string;canAdvise:boolean;args:URLSearchParams;request:CaseRequest;rows:RecordRow[];view:string;client:boolean},feed:ClaimSnapshot):()=>void;
