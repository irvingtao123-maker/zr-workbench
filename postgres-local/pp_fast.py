"""PP-OCRv6 inference using locally converted weights."""
import os,sys,io,time,json,functools
from pp_batch import BASE,ROOT,OUT,render
sys.path.extend([str(BASE/'fast-stage'),str(BASE/'fast-ocr')])
os.environ['PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK']='True'
os.environ['PADDLE_PDX_CACHE_HOME']=str(BASE/'ppcache')
def model(kind):return ROOT/'data/ocr-models'/('PP-OCRv6_medium_'+kind+'_infer')
def convert():
    import paddle
    import paddle2onnx
    for k in ('det','rec'):
        d=model(k)
        paddle2onnx.export(model_filename=str(d/'inference.json'),params_filename=str(d/'inference.pdiparams'),save_file=str(OUT/(k+'.onnx')),opset_version=17)
def setup():
    import onnxruntime as ort,numpy as np,cv2,yaml
    from paddlex.inference.models.text_detection.processors import DBPostProcess
    cv2.setNumThreads(1)
    opts=ort.SessionOptions()
    opts.log_severity_level=3
    opts.intra_op_num_threads=int(os.getenv('ZR_THREADS','3'))
    opts.add_session_config_entry('session.intra_op.allow_spinning','0')
    def load(k):
        if os.getenv('ZR_CORE'):
            import onnx
            obj=onnx.load(str(OUT/(k+'.onnx')))
            shape=[1,3,768,768] if k=='det' else [8,3,48,320]
            for dim,v in zip(obj.graph.input[0].type.tensor_type.shape.dim,shape):dim.dim_value=v
            session=ort.InferenceSession(obj.SerializeToString(),opts,providers=[('CoreMLExecutionProvider',{'ModelFormat':'MLProgram','MLComputeUnits':'ALL','RequireStaticInputShapes':'1','ModelCacheDirectory':str(OUT)}),'CPUExecutionProvider'])
        else:session=ort.InferenceSession(str(OUT/(k+'.onnx')),opts,providers=['CPUExecutionProvider'])
        input_name=session.get_inputs()[0].name
        return lambda x:session.run(None,{input_name:np.ascontiguousarray(x,dtype=np.float32)})[0]
    det,rec=load('det'),load('rec')
    chars=['']+yaml.safe_load((model('rec')/'inference.yml').read_text())['PostProcess']['character_dict']+[' ']
    post=DBPostProcess(thresh=.2,box_thresh=.45,unclip_ratio=1.4)
    def forward(im):
        arr=np.asarray(im)[:,:,::-1]
        H,W=arr.shape[:2];scale=min(1,1024/max(H,W))
        h,w=[max(32,round(x*scale/32)*32) for x in (H,W)]
        if os.getenv('ZR_CORE'):h=w=768
        x=cv2.resize(arr,(w,h)).astype(np.float32)/255.
        x=(x-np.asarray([.485,.456,.406],dtype='f'))/np.asarray([.229,.224,.225],dtype='f')
        output=det(x.transpose(2,0,1)[None])
        polys,scores=post.process(output[0],[H,W,h/H,w/W],.2,.45,1.4)
        crops=[]
        for poly in polys:
            a,b,c,d=poly.astype(np.float32)
            cw,ch=int(max(np.linalg.norm(a-b),np.linalg.norm(c-d))),int(max(np.linalg.norm(a-d),np.linalg.norm(b-c)))
            if min(cw,ch)<2:continue
            x0,y0=poly.min(0);x1,y1=poly.max(0)
            mat=cv2.getPerspectiveTransform(poly.astype(np.float32),np.float32([[0,0],[cw,0],[cw,ch],[0,ch]]))
            crop=cv2.warpPerspective(arr,mat,(cw,ch),borderMode=cv2.BORDER_REPLICATE)
            if ch/cw>1.5:crop=np.rot90(crop);cw,ch=ch,cw
            width=min(1600,max(16,int(np.ceil(48*cw/ch))))
            crops.append((width,cv2.resize(crop,(width,48)),[int(v) for v in (x0,y0,x1-x0,y1-y0)]))
        crops.sort(key=lambda x:x[0])
        boxes=[]
        for i in range(0,len(crops),8):
            batch=crops[i:i+8]
            width=max(160,32*((batch[-1][0]+31)//32))
            core=os.getenv('ZR_CORE')
            if core:width=320
            inputs=np.zeros((8 if core else len(batch),3,48,width),np.float32)
            for j,(cw,crop,_) in enumerate(batch):
                if cw>width:crop=cv2.resize(crop,(width,48));cw=width
                inputs[j,:,:,:cw]=crop.transpose(2,0,1).astype('f')/127.5-1
            pred=rec(inputs)
            for (cw,crop,(x,y,w,h)),probs in zip(batch,pred):
                ids=probs.argmax(1)
                mask=(ids>0)&np.r_[True,ids[1:]!=ids[:-1]]
                text=''.join(chars[j] for j in ids[mask]).strip()
                if text and w>0 and h>0:boxes.append(dict(x=x,y=y,w=w,h=h,text=text,score=round(float(probs.max(1)[mask].mean()),4)))
        return sorted(boxes,key=lambda b:(b['y']//12,b['x']))
    return forward
if __name__=='__main__':
    if 'convert' in sys.argv:convert()
    else:
        forward=setup()
        for p in sys.argv[1:]:
            from PIL import Image
            t=time.time();boxes=forward(Image.open(p).convert('RGB'))
            text=''.join(x['text'] for x in boxes).replace(',','')
            print(len(boxes),round(time.time()-t,2),flush=True)
