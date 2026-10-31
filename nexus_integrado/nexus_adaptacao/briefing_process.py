"""One bounded spawn operation; no retries, payload/exception logging or fork."""
import multiprocessing,time,os

class ProcessUnavailable(RuntimeError):pass

def _invoke(pipe,function,args):
    # No library/provider stdout/stderr from the disposable custody/HTTP worker.
    if multiprocessing.current_process().name!='MainProcess':
        with open(os.devnull,'w') as sink:
            os.dup2(sink.fileno(),1);os.dup2(sink.fileno(),2)
    try:
        value=function(*args)
        pipe.send((True,value))
    except BaseException:
        try:pipe.send((False,None))
        except BaseException:pass
    finally:pipe.close()

def bounded_call(function,args,*,timeout_seconds,context=None,clock=time.monotonic):
    if type(timeout_seconds) not in (int,float) or not .25<timeout_seconds<=5:
        raise ProcessUnavailable('Process deadline unavailable')
    deadline=clock()+timeout_seconds
    ctx=context or multiprocessing.get_context('spawn')
    if callable(getattr(ctx,'get_start_method',None)) and ctx.get_start_method()!='spawn':
        raise ProcessUnavailable('Fresh spawn context required')
    parent,child=ctx.Pipe(duplex=False)
    process=ctx.Process(target=_invoke,args=(child,function,args));started=False
    try:
        process.start();started=True;child.close()
        remaining=deadline-clock()-.25
        if remaining<=0 or not parent.poll(remaining):raise ProcessUnavailable('Process deadline exceeded')
        ok,value=parent.recv()
        if clock()>=deadline or ok is not True:raise ProcessUnavailable('Process result unavailable')
        return value
    except Exception:
        raise ProcessUnavailable('Protected process unavailable') from None
    finally:
        parent.close();child.close()
        if started:
            if process.is_alive():process.terminate()
            process.join(timeout=.1)
            if process.is_alive():process.kill();process.join(timeout=.1)
            if process.is_alive():raise ProcessUnavailable('Process termination unconfirmed')
            process.close()
